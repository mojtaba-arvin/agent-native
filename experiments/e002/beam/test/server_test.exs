defmodule AgentNativeE002Beam.ServerTest do
  use ExUnit.Case, async: true

  alias AgentNativeE002Beam.Server

  test "health route is deterministic" do
    assert Server.route("GET", "/health") == {:response, 200, "ok"}
  end

  test "work route accepts bounded durations" do
    assert Server.route("GET", "/work?ms=20") == {:work, 20}
    assert Server.route("GET", "/work?ms=900") == {:work, 900}
  end

  test "invalid work duration is rejected" do
    assert Server.route("GET", "/work?ms=invalid") == {:response, 400, "invalid ms"}
    assert Server.route("GET", "/work?ms=9000") == {:response, 400, "invalid ms"}
  end

  test "unknown path and method have stable outcomes" do
    assert Server.route("GET", "/missing") == {:response, 404, "not found"}
    assert Server.route("POST", "/health") == {:response, 405, "method not allowed"}
  end

  test "work completes while the client remains connected" do
    {listener, client, server} = socket_pair()
    on_exit(fn ->
      :gen_tcp.close(listener)
      :gen_tcp.close(client)
      :gen_tcp.close(server)
    end)

    assert Server.await_work(server, 20) == :ok
  end

  test "work is cancelled promptly after client disconnect" do
    {listener, client, server} = socket_pair()
    on_exit(fn ->
      :gen_tcp.close(listener)
      :gen_tcp.close(client)
      :gen_tcp.close(server)
    end)

    :gen_tcp.close(client)
    assert Server.await_work(server, 1_000) == :cancelled
  end

  test "work is cancelled when a client sends unexpected pipelined data" do
    {listener, client, server} = socket_pair()
    on_exit(fn ->
      :gen_tcp.close(listener)
      :gen_tcp.close(client)
      :gen_tcp.close(server)
    end)

    :ok = :gen_tcp.send(client, "unexpected")
    assert Server.await_work(server, 1_000) == :cancelled
  end

  test "graceful stop waits for an accepted request to finish" do
    {:ok, pid, port} = Server.start_link(0)
    {:ok, client} = :gen_tcp.connect({127, 0, 0, 1}, port, [:binary, active: false])

    :ok =
      :gen_tcp.send(
        client,
        "GET /work?ms=150 HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
      )

    assert_receive {:request_accepted, ^pid}, 1_000
    stop_result = Server.stop(pid)
    response = receive_response(client, [])

    assert response =~ "200 OK"
    assert response =~ "completed:150"
    assert stop_result == :ok
    :gen_tcp.close(client)
  end

  test "completed handlers are reaped before admitting the next connection" do
    {:ok, pid, port} = Server.start_link(0)

    for _index <- 1..70 do
      {:ok, client} = :gen_tcp.connect({127, 0, 0, 1}, port, [:binary, active: false])
      :ok = :gen_tcp.send(client, "GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
      response = receive_response(client, [])
      assert response =~ "200 OK"
      :gen_tcp.close(client)
      Process.sleep(5)
    end

    {:ok, final_client} = :gen_tcp.connect({127, 0, 0, 1}, port, [:binary, active: false])
    :ok = :gen_tcp.send(final_client, "GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
    final_response = receive_response(final_client, [])
    assert final_response =~ "200 OK"
    :gen_tcp.close(final_client)
    assert Server.stop(pid) == :ok
  end

  test "server shutdown drains a disconnected client without waiting for its work deadline" do
    {:ok, pid, port} = Server.start_link(0)
    {:ok, client} = :gen_tcp.connect({127, 0, 0, 1}, port, [:binary, active: false])

    :ok =
      :gen_tcp.send(
        client,
        "GET /work?ms=600 HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
      )

    assert_receive {:request_accepted, ^pid}, 1_000
    :ok = :gen_tcp.close(client)

    started = System.monotonic_time(:millisecond)
    assert Server.stop(pid) == :ok
    elapsed = System.monotonic_time(:millisecond) - started
    assert elapsed < 400
  end

  defp receive_response(socket, chunks) do
    case :gen_tcp.recv(socket, 0, 3_000) do
      {:ok, chunk} -> receive_response(socket, [chunk | chunks])
      {:error, :closed} -> chunks |> Enum.reverse() |> IO.iodata_to_binary()
      {:error, reason} -> flunk("HTTP response did not complete: #{inspect(reason)}")
    end
  end

  defp socket_pair do
    {:ok, listener} =
      :gen_tcp.listen(0, [:binary, active: false, reuseaddr: true, ip: {127, 0, 0, 1}])

    {:ok, {{127, 0, 0, 1}, port}} = :inet.sockname(listener)
    {:ok, client} = :gen_tcp.connect({127, 0, 0, 1}, port, [:binary, active: false])
    {:ok, server} = :gen_tcp.accept(listener)
    {listener, client, server}
  end
end
