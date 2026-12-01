"""push 指令的唯一字面：bin/push-plan 印的建議指令與 bash_guard 交給 Mike 的快照 push 指令都由這裡組，兩邊一致。"""
import shlex


def push_command(main, remote, commit, branch):
    return f"git -C {shlex.quote(main)} push {shlex.quote(remote)} {commit}:{shlex.quote(branch)}"
