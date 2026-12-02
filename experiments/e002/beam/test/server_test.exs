defmodule AgentNativeE002Beam.ServerTest do
  use ExUnit.Case, async: false

  alias AgentNativeE002Beam.Server

  setup do
    assert {:ok, server, port} = Server.start_link(0)
    on_exit(fn -> Server.shutdown(server) end)
    %{server: server, port: port}
  end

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

  test "graceful shutdown stops accepting and drains an in-flight request", %{server: server, port: port} do
    socket = connect(port)
    :ok = :gen_tcp.send(socket, "GET /work?ms=180 HTTP/1.1\\r\\nHost: localhost\\r\\n\\r\\n")
    monitor = Process.monitor(server)

    Process.sleep(30)
    Server.shutdown(server)

    assert_receive {:DOWN, ^monitor, :process, ^server, _reason}, 2_000
    response = recv_all(socket, [])
    assert response =~ "200 OK"
    assert response =~ "completed:180"
    :gen_tcp.close(socket)
  end

  test "client disconnect cancels work and does not hold graceful drain", %{server: server, port: port} do
    socket = connect(port)
    :ok = :gen_tcp.send(socket, "GET /work?ms=600 HTTP/1.1\\r\\nHost: localhost\\r\\n\\r\\n")
    Process.sleep(30)
    :ok = :gen_tcp.close(socket)

    monitor = Process.monitor(server)
    Server.shutdown(server)

    assert_receive {:DOWN, ^monitor, :process, ^server, _reason}, 400
  end

  defp recv_all(socket, chunks) do
    case :gen_tcp.recv(socket, 0, 1_000) do
      {:ok, chunk} -> recv_all(socket, [chunk | chunks])
      {:error, :closed} -> IO.iodata_to_binary(Enum.reverse(chunks))
    end
  end

  defp connect(port) do
    {:ok, socket} = :gen_tcp.connect({127, 0, 0, 1}, port, [:binary, active: false])
    socket
  end
end
