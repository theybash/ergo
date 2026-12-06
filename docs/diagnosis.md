# Phone diagnosis

More > Config > Phone diagnosis (folded, near Health) shows observations from the phone and page. The work and demo views leave it out. Each resume groups measured delays. Missing evidence stays unknown. A desktop capture contains page events only. Install the new Android build to collect native evidence on the phone.

The native side records lifecycle, away duration, reload and cover steps, renderer state, one main-queue delay on resume, available memory and unseen Android process exits. The stream records attempts, connections, digests, dispatch delay and closed connections. Call events record ring, Answer, start and end. The native call (NativeCall.kt) records its own steps, described below. The page records startup, a drawn-frame scouttone (not an input-readiness claim), navigation timings, visibility, reloads, long tasks, frame gaps during the first 20 visible seconds, slow or failed requests including response body read and parse and call states.

Each event has installation and process IDs, a sequence, wall time and elapsed time. Page events include page instance, performance time and time origin. A bridge round trip pairs the native clock with the page clock and states the round-trip uncertainty. Phone and laptop clocks must not be subtracted. Exit records include their original time, reason and memory numbers. No trace files are opened. Android exit reason numbers follow ApplicationExitInfo. Stream close reasons are 0 for EOF, 1 for timeout, 2 for transport error, 3 for other failure. Native call failure stages are 1 door, 2 peer connection, 3 offer and routes, 4 offer to the daemon, 5 answer set, 6 connection failed, 7 data channel closed and 8 nothing prepared at Answer. Native hang up reasons are 0 hang up (his tap or the agent's end_call), 1 failed, 2 channel closed and 3 other. Request route numbers are 1 for state, 2 for agent routes, 3 for voice and 4 for other. Call page stages are 0 connecting, 1 listening, 2 speaking, 3 thinking, 4 ended, 5 error, 6 paused and 7 waiting.

Only fixed event names and bounded numeric fields are accepted, on both the phone and daemon. No messages, notifications, typed words, request bodies, error messages, raw URLs, addresses, tokens, audio, screenshots or crash dumps enter this store. The daemon validates the full batch before storing it. Unknown fields or strings reject the batch.

The phone writes on a bounded worker queue into eight roughly 256 KiB segments in app-private no-backup storage. One pending batch is at most 180 KiB of recent events. Compression and disk work never run on the main thread. Queue drops are counted in the next successful upload. A crash can lose unflushed records.

Uploads happen on resume, recovered long stalls, first page frame, navigation completion, stream recovery, call end, a found process exit, or an explicit capture. There is no upload timer or network probe. Failed pending data retries only on a later event. If a pending retry succeeds, newer evidence waits for the next event. A saved batch keeps its ID until acknowledgement. The daemon removes repeated event sequences from the view. Uploads are limited to 64 KiB compressed, 256 KiB decoded and 1 MiB of automatic request bytes per day. Explicit captures may exceed the daily limit. Request, decoded and acknowledgement byte counts are recorded, excluding tunnel overhead.

The destination is the packaged Daemon.base, never page or stream input. Only HTTPS is allowed in release, and redirects are refused. No account credentials are attached. The existing phone stream carries a capture request with one fixed event name and a validated random ID. An offline phone can miss that request; the UI says so.

The daemon keeps batches in var/diagnosis for seven days, capped at 50 MiB. Upload and capture routes are console-only. Read routes require the console or a registered personal agent. Work agents cannot read this store. The page capture is explicit, same-origin and refuses redirects.

Limits: call steps report observed scouttones, not a full peer-connection trace or proof that a person heard audio. Native queue measurement begins only when Android schedules the app. A process killed before startup can leave no record. A missing scouttone remains unknown. There is no background polling, remote analytics or change to Android battery settings.

Reference APIs: https://developer.android.com/reference/android/app/ApplicationExitInfo and https://developer.android.com/reference/android/webkit/WebViewRenderProcessClient.

## Availability timeline

Each native resume increments a process-local number. Events carry that number, so a page reload stays in the same resume while a later resume cannot borrow its ready event. The first 60 seconds form one timeline. Old builds without resume numbers still show raw events. A mounted React tree followed by two frame callbacks emits `page_ready`; this is a drawing scouttone, not proof that every control works. A later visible page emits another scouttone.

The page pairs its performance clock with Android elapsed time at startup and on visibility. A timeline uses only a pair from the same resume and page instance. The bridge round-trip midpoint gives an estimate with half the round-trip time as uncertainty. Without a pair, page time means native bridge receipt, not page execution time. Phone wall time is a label only. Laptop receipt time orders captured batches; it never measures phone delay. Nothing claims to measure the time before Android schedules resume.

Existing JSON replies include `Server-Timing: ergo;dur=<milliseconds>`. It measures the handler from parsed headers to JSON response headers, including body read and JSON work before that point. Existing page requests retain this number beside their complete duration, status and coarse route number. This adds no network call. A reply proves that handler answered, not that every daemon subsystem is healthy. A difference includes transport, response body, parsing and page scheduling; it never proves a network wake. Errors with no reply remain unknown. Compression/send time is outside the handler measurement.

Labels name only observations: native main queue delay, renderer stall/exit, a long page task, a slow daemon handler, or unexplained delay outside the handler. A one-second threshold selects delay labels, not a root-cause verdict. The source fold retains clock basis and uncertainty. Missing or old-build scouttones show Unknown. Backgrounded requests and queued bridge events may overlap a resume; their durations are not added into a total freeze estimate.

A torn ring line cannot stop later uploads. Upload selection skips malformed records, including NUL bytes, and keeps valid events on both sides. A malformed pending batch is discarded and rebuilt from the ring. The next upload acknowledgement records the rejected-read count; a damaged line still present in the ring can be counted again on a later scan. The emulator exposed this fault with one torn line among 325 records.

## Native call

NativeCall.kt runs an agent's call with WebRTC and no WebView. Each step is a fixed event with the call's 12 hex digit ID as a number (`call_key`), so ring, Answer and end pair up without any text:

- `ncall_ring_ready`: the ring is prepared. `duration_ms` is the preparation time, `count` the number of network routes.
- `ncall_answer`: Answer tapped. `stage` is 1 when the ring was fully prepared, 0 when it was still preparing.
- `ncall_offer_sent`: the offer goes to the daemon. `duration_ms` from the tap.
- `ncall_answer_set`: the daemon's answer is set on the peer connection. `duration_ms` from the tap.
- `ncall_connected`: the connection is up. `duration_ms` from the tap.
- `ncall_first_speech`: her first words arrive on the data channel. `duration_ms` from the tap. This is the nearest sign of remote audio the phone can see. It is not proof that he heard it.
- `ncall_hangup`: the call ends. `reason` is a hang up code, `duration_ms` the connected time.
- `ncall_failed`: a step failed. `stage` is a stage code. The exception text is never kept.
- `ncall_drop`: a prepared call was declined, missed or left for the web.

The call end uploads at once. The screen groups these by call, with offsets on the phone's own clock from Answer.
