#!/usr/bin/env python3
"""Start the daemon.

    python3 run.py

Then publish it to the tailnet, which is what supplies both the name and the certificate:

    tailscale serve --bg --https 443 http://127.0.0.1:8080

Never `tailscale funnel`. That is the sibling command that publishes to the open internet, and
it would remove the only thing holding the door shut.

One process, and this file is the list of what is inside it: the console it serves, the terminals
it owns, the schedule, the bridges, and the supervision of the servers agents write. That was
decided against splitting it in two, on 18 August. A split costs a versioned interface, retries
across a network hop and boot ordering, and buys crash isolation that timeouts and threads mostly
provide. Timeouts before supervisors: split it when something actually hangs.
"""

import ipaddress
import os
import signal
import threading

from commandcenter import (broker, config, cron, inbox, logs, server, servers, starter, status,
                           telegram, watch)


def main():
    # Before anything else, so a failure during startup lands in the file rather than nowhere.
    logs.setup()
    log = logs.get("daemon")

    # A new house gets its assistant and creator before anything can ask for them.
    starter.seed()
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    status.follow_broker()
    servers.follow_broker()
    httpd = server.serve()

    # The process writes its own pid. A wrapper script cannot: setsid forks, so the pid the
    # shell sees belongs to a process that has already gone, and every later stop signals
    # nothing. That cost twenty minutes of "address already in use".
    pidfile = os.environ.get("PLATFORM_PIDFILE")
    if pidfile:
        with open(pidfile, "w") as fh:
            fh.write(str(os.getpid()))

    from commandcenter import instructions, phone, sampler
    sampler.install()

    log.info("state %s, views %s, logs %s", config.VAR, config.VIEWS, logs.current_file())
    log.info("frontend %s", config.WEB)
    if config.WEB == config.ROOT / "web" and any(
            not (config.WEB / "vendor" / name).is_file()
            for name in ("xterm.css", "xterm.js", "addon-fit.js")):
        log.warning("legacy console terminal files are missing. Run tools/fetch-vendor.sh")
    bind, port = httpd.server_address
    if ipaddress.ip_address(bind).is_loopback:
        log.info("door: loopback bind. Direct connections are local")
    else:
        log.info("door: loopback and tailnet peers%s", " or a valid bearer token" if config.TOKEN else "")

    http_thread = threading.Thread(target=httpd.serve_forever, name="http", daemon=True)
    cron_thread = inbox_thread = None
    try:
        instructions.recover()
        # Missed jobs are recorded before HTTP can accept requests or restored agents can run.
        telegram.start()
        cron.recover_closed_tasks()
        cron.catch_up()
        if stop.is_set():
            return

        phone.start()
        # Restored agents can call the tools as soon as they wake.
        http_thread.start()
        log.info("daemon up on http://%s:%s", bind, port)
        servers.start()
        servers.restore()
        broker.restore()
        server.start_background()
        cron_thread = cron.start()
        watch.start()
        inbox_thread = inbox.start()
        stop.wait()
    finally:
        log.info("stopping")
        status.stopping()
        httpd.draining = True
        cron.stop()
        inbox.stop()
        if http_thread.is_alive():
            httpd.shutdown()
        watch.stop()
        telegram.stop()
        for worker in (cron_thread, inbox_thread):
            if worker is not None:
                worker.join(timeout=5)
        servers.stop_all()
        broker.shutdown_all()
        httpd.server_close()
        log.info("stopped")


if __name__ == "__main__":
    main()
