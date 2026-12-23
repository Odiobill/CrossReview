"""Own the native CLI group until its controller closes the socket or dies."""
import os
import select
import signal
import socket
import subprocess
import sys


def terminate_group(process: subprocess.Popen) -> None:
    # Kill the group even if its original leader has already exited.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        if sig == signal.SIGTERM:
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
    process.wait(timeout=2)


def guard(control: socket.socket, binary_fd: int, command: list[str]) -> int:
    # Only the guard inherits the control socket. The CLI owns its ACP pipes.
    child = subprocess.Popen(command, executable=f'/proc/self/fd/{binary_fd}',
                             pass_fds=(binary_fd,), start_new_session=True)
    try:
        for fd in (0, 1, 2, binary_fd):
            os.close(fd)
        # A pidfd observes exit without reaping and releasing the group leader's PID.
        poller = select.poll()
        poller.register(control, select.POLLIN)
        poller.register(os.pidfd_open(child.pid), select.POLLIN)
        control.sendall(b'1')
        poller.poll()
    finally:
        terminate_group(child)
    return child.returncode


if __name__ == '__main__':
    with socket.socket(fileno=int(sys.argv[1])) as channel:
        sys.exit(guard(channel, int(sys.argv[2]), sys.argv[3:]))
