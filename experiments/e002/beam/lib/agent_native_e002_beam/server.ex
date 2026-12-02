defmodule AgentNativeE002Beam.Server do
  @max_concurrent 64
  @deadline_ms 750
  @cancellation_poll_ms 10
  @accept_poll_ms 100
  @drain_timeout_ms 6_000

  def main do
    serve(8080, nil)
  end

  @doc false
  def start_link(port \\ 8080) when port in 0..65_535 do
    parent = self()
    pid = spawn(fn -> serve(port, parent) end)

    receive do
      {:server_started, ^pid, actual_port} -> {:ok, pid, actual_port}
      {:server_start_failed, ^pid, reason} -> {:error, reason}
    after
      5_000 -> {:error, :startup_timeout}
    end
  end

  @doc false
  def stop(pid, timeout_ms \\ @drain_timeout_ms + 1_000) when is_pid(pid) do
    monitor = Process.monitor(pid)
    send(pid, :shutdown)

    receive do
      {:server_stopped, ^pid, result} ->
        receive do
          {:DOWN, ^monitor, :process, ^pid, _reason} -> result
        after
          1_000 -> Process.demonitor(monitor, [:flush]); result
        end

      {:DOWN, ^monitor, :process, ^pid, reason} ->
        {:error, {:server_exited, reason}}
    after
      timeout_ms ->
        Process.demonitor(monitor, [:flush])
        {:error, :shutdown_timeout}
    end
  end

  def route("GET", "/health"), do: {:response, 200, "ok"}
  def route("GET", "/stream"), do: :stream

  def route("GET", target) do
    uri = URI.parse(target)

    if uri.path == "/work" do
      case decode_ms(uri.query) do
        {:ok, ms} when ms in 0..5000 -> {:work, ms}
        _ -> {:response, 400, "invalid ms"}
      end
    else
      {:response, 404, "not found"}
    end
  end

  def route(_method, _target), do: {:response, 405, "method not allowed"}

  @doc false
  def await_work(_socket, remaining_ms) when remaining_ms <= 0, do: :ok

  def await_work(socket, remaining_ms) do
    interval = min(remaining_ms, @cancellation_poll_ms)
    Process.sleep(interval)

    case :gen_tcp.recv(socket, 0, 0) do
      {:error, :timeout} -> await_work(socket, remaining_ms - interval)
      {:error, :closed} -> :cancelled
      {:ok, _unexpected_data} -> :cancelled
      {:error, _reason} -> :cancelled
    end
  end

  defp serve(port, parent) do
    with {:ok, listener} <- :gen_tcp.listen(port, [
           :binary,
           packet: :line,
           active: false,
           reuseaddr: true,
           ip: {127, 0, 0, 1},
           backlog: 1024
         ]),
         {:ok, {{127, 0, 0, 1}, actual_port}} <- :inet.sockname(listener) do
      counter = :atomics.new(1, signed: false)
      if parent, do: send(parent, {:server_started, self(), actual_port})
      result = accept_loop(listener, counter, parent)
      if parent, do: send(parent, {:server_stopped, self(), result})
      result
    else
      {:error, reason} = error ->
        if parent, do: send(parent, {:server_start_failed, self(), reason})
        error
    end
  end

  defp decode_ms("ms=" <> value) when value != "" do
    if String.match?(value, ~r/^[0-9]+$/) do
      case Integer.parse(value) do
        {number, ""} when number <= 5000 -> {:ok, number}
        _ -> :error
      end
    else
      :error
    end
  end

  defp decode_ms(_query), do: :error

  defp accept_loop(listener, counter, parent) do
    case :gen_tcp.accept(listener, @accept_poll_ms) do
      {:ok, socket} ->
        if parent, do: send(parent, {:request_accepted, self()})
        active = :atomics.add_get(counter, 1, 1)

        cond do
          active > @max_concurrent ->
            :atomics.sub(counter, 1, 1)
            send_response(socket, 503, "overloaded")
            :gen_tcp.close(socket)

          true ->
            case Task.start(fn -> handle(socket, counter) end) do
              {:ok, _pid} -> :ok
              {:error, _reason} ->
                :atomics.sub(counter, 1, 1)
                send_response(socket, 503, "overloaded")
                :gen_tcp.close(socket)
            end
        end

        accept_loop(listener, counter, parent)

      {:error, :timeout} ->
        receive do
          :shutdown ->
            :ok = :gen_tcp.close(listener)
            wait_for_drain(counter, System.monotonic_time(:millisecond) + @drain_timeout_ms)
        after
          0 -> accept_loop(listener, counter, parent)
        end

      {:error, :closed} ->
        :ok

      {:error, reason} ->
        raise "accept failed: #{inspect(reason)}"
    end
  end

  defp wait_for_drain(counter, deadline) do
    cond do
      :atomics.get(counter, 1) == 0 ->
        :ok

      System.monotonic_time(:millisecond) >= deadline ->
        {:error, :drain_timeout}

      true ->
        Process.sleep(10)
        wait_for_drain(counter, deadline)
    end
  end

  defp handle(socket, counter) do
    try do
      with {:ok, request_line} <- :gen_tcp.recv(socket, 0, 5000),
           :ok <- read_headers(socket),
           [method, target, _version] <- String.split(String.trim(request_line), " ", parts: 3) do
        dispatch(socket, route(method, target))
      else
        _ -> send_response(socket, 400, "invalid request")
      end
    after
      :atomics.sub(counter, 1, 1)
      :gen_tcp.close(socket)
    end
  end

  defp read_headers(socket) do
    case :gen_tcp.recv(socket, 0, 5000) do
      {:ok, "\r\n"} -> :ok
      {:ok, _header} -> read_headers(socket)
      {:error, reason} -> {:error, reason}
    end
  end

  defp dispatch(socket, {:response, status, body}), do: send_response(socket, status, body)

  defp dispatch(socket, {:work, ms}) when ms > @deadline_ms do
    case await_work(socket, @deadline_ms) do
      :ok -> send_response(socket, 504, "deadline exceeded")
      :cancelled -> :cancelled
    end
  end

  defp dispatch(socket, {:work, ms}) do
    case await_work(socket, ms) do
      :ok -> send_response(socket, 200, "completed:#{ms}")
      :cancelled -> :cancelled
    end
  end

  defp dispatch(socket, :stream) do
    :gen_tcp.send(socket, [
      "HTTP/1.1 200 OK\r\n",
      "content-type: application/octet-stream\r\n",
      "transfer-encoding: chunked\r\n",
      "connection: close\r\n\r\n"
    ])

    Enum.each(1..3, fn index ->
      chunk = "chunk-#{index}\n"
      :gen_tcp.send(socket, [Integer.to_string(byte_size(chunk), 16), "\r\n", chunk, "\r\n"])
    end)

    :gen_tcp.send(socket, "0\r\n\r\n")
  end

  defp send_response(socket, status, body) do
    reason =
      case status do
        200 -> "OK"
        400 -> "Bad Request"
        404 -> "Not Found"
        405 -> "Method Not Allowed"
        503 -> "Service Unavailable"
        504 -> "Gateway Timeout"
      end

    :gen_tcp.send(socket, [
      "HTTP/1.1 #{status} #{reason}\r\n",
      "content-type: text/plain; charset=utf-8\r\n",
      "content-length: #{byte_size(body)}\r\n",
      "connection: close\r\n\r\n",
      body
    ])
  end
end
