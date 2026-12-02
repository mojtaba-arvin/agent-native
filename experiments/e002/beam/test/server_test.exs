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

  defp socket_pair do
    {:ok, listener} =
      :gen_tcp.listen(0, [:binary, active: false, reuseaddr: true, ip: {127, 0, 0, 1}])

    {:ok, {{127, 0, 0, 1}, port}} = :inet.sockname(listener)
    {:ok, client} = :gen_tcp.connect({127, 0, 0, 1}, port, [:binary, active: false])
    {:ok, server} = :gen_tcp.accept(listener)
    {listener, client, server}
  end
end
