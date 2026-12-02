defmodule AgentNativeE002Beam.Server do
  @max_concurrent 64
  @deadline_ms 750
  @drain_timeout_ms 5_000
  @disconnect_poll_ms 20

  def main do
    run(8080, self())
  end

  def start_link(port \\ 0) do
    caller = self()
    pid = spawn(fn -> run(port, caller) end)

    receive do
      {:server_started, ^pid, actual_port} -> {:ok, pid, actual_port}
      {:server_start_failed, ^pid, reason} -> {:error, reason}
    after
      5_000 -> {:error, :start_timeout}
    end
  end

  def shutdown(pid) when is_pid(pid), do: send(pid, :shutdown)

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

  defp run(port, notify) do
    case :gen_tcp.listen(port, [
           :binary,
           packet: :line,
           active: false,
           reuseaddr: true,
           ip: {127, 0, 0, 1},
           backlog: 1024
         ]) do
      {:ok, listener} ->
        {:ok, {_address, actual_port}} = :inet.sockname(listener)
        send(notify, {:server_started, self(), actual_port})
        accept_loop(listener, %{}, :atomics.new(1, signed: false))

      {:error, reason} ->
        send(notify, {:server_start_failed, self(), reason})
    end
  end

  defp accept_loop(listener, active, counter) do
    receive do
      :shutdown ->
        :gen_tcp.close(listener)
        drain(active, System.monotonic_time(:millisecond) + @drain_timeout_ms)
    after
      0 ->
        case :gen_tcp.accept(listener, 100) do
          {:ok, socket} ->
            {pid, ref} =
              spawn_monitor(fn ->
                receive do
                  {:serve, owned_socket} -> handle(owned_socket, counter)
                end
              end)

            case :gen_tcp.controlling_process(socket, pid) do
              :ok ->
                send(pid, {:serve, socket})
                accept_loop(listener, Map.put(active, ref, pid), counter)

              {:error, _reason} ->
                Process.exit(pid, :kill)
                :gen_tcp.close(socket)
                accept_loop(listener, active, counter)
            end

          {:error, :timeout} ->
            accept_loop(listener, collect_finished(active), counter)

          {:error, :closed} ->
            drain(active, System.monotonic_time(:millisecond) + @drain_timeout_ms)

          {:error, reason} ->
            :gen_tcp.close(listener)
            drain(active, System.monotonic_time(:millisecond) + @drain_timeout_ms)
            raise "accept failed: #{inspect(reason)}"
        end
    end
  end

  defp collect_finished(active) do
    receive do
      {:DOWN, ref, :process, _pid, _reason} -> Map.delete(active, ref)
    after
      0 -> active
    end
  end

  defp drain(active, deadline) when map_size(active) == 0, do: :ok

  defp drain(active, deadline) do
    remaining = deadline - System.monotonic_time(:millisecond)

    if remaining <= 0 do
      Enum.each(active, fn {_ref, pid} -> Process.exit(pid, :kill) end)
      await_terminated(active)
    else
      receive do
        {:DOWN, ref, :process, _pid, _reason} ->
          drain(Map.delete(active, ref), deadline)
      after
        min(remaining, 50) ->
          drain(active, deadline)
      end
    end
  end

  defp await_terminated(active) when map_size(active) == 0, do: :ok

  defp await_terminated(active) do
    receive do
      {:DOWN, ref, :process, _pid, _reason} ->
        await_terminated(Map.delete(active, ref))
    after
      1_000 -> :ok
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

  defp handle(socket, counter) do
    active = :atomics.add_get(counter, 1, 1)

    if active > @max_concurrent do
      :atomics.sub(counter, 1, 1)
      send_response(socket, 503, "overloaded")
      :gen_tcp.close(socket)
    else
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
  end

  defp read_headers(socket) do
    case :gen_tcp.recv(socket, 0, 5000) do
      {:ok, "\r\n"} -> :ok
      {:ok, _header} -> read_headers(socket)
      {:error, reason} -> {:error, reason}
    end
  end

  defp dispatch(socket, {:response, status, body}), do: send_response(socket, status, body)

  defp dispatch(socket, {:work, ms}) do
    deadline = System.monotonic_time(:millisecond) + min(ms, @deadline_ms)

    case wait_for_work_or_disconnect(socket, deadline) do
      :disconnected ->
        :cancelled

      :completed when ms > @deadline_ms ->
        send_response(socket, 504, "deadline exceeded")

      :completed ->
        send_response(socket, 200, "completed:#{ms}")
    end
  end

  defp wait_for_work_or_disconnect(socket, deadline) do
    remaining = deadline - System.monotonic_time(:millisecond)

    if remaining <= 0 do
      :completed
    else
      case :gen_tcp.recv(socket, 0, min(remaining, @disconnect_poll_ms)) do
        {:error, :timeout} -> wait_for_work_or_disconnect(socket, deadline)
        {:error, :closed} -> :disconnected
        {:error, _reason} -> :disconnected
        {:ok, _unexpected_data} -> wait_for_work_or_disconnect(socket, deadline)
      end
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
