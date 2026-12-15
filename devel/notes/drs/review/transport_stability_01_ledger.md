# `transport-stability-01`: ledger of cherry-picked items

Branch for the "transport stability" rows of the 2026-12-07 sequencing notes
(`open_issue_sequencing_2026-12-07.md`, rows 2 and 4). It takes items from other GitHub issues; this
table says which, and where each stands, so the parent issues can be updated. Item details are in the
transport review (`transport_review_2026-11-16.md` §6), each with a "Fixed on
`transport-stability-01`" note. Tests: `tests/manual/remote/test_transport_stability.py` (in the
`remote` quick-test suite already, so nothing in `tests/ci/` changed).

| Item | Parent issue | What it was | Status on this branch | Test |
|---|---|---|---|---|
| RK-3 | #47 | An undecodable frame silently killed the supervisor's relay for that worker | **Done** | `test_rk3_*` (6) |
| RK-4 | #47 | Background `run()` tasks unobserved: a dead link showed only as timeouts | **Done** | `test_rk4_rk5_*` |
| RK-6 | #47 | Kernel-side transport never reported connected; kernel-originated messages held forever | **Done** | `test_rk6_*` (2) |
| RK-5 | #47 | `KernelClientTransport.run`: tight error loop, `comm_close` ignored, no check on open, `RuntimeError` | **Done** (all five bullets; the inline-callback bullet is RK-8) | `test_rk4_rk5_*`, `test_rk5_*` (3) |
| RK-2 | #47 | One comm serialised every remote call | **Done**, wire-compatible both ways, no fingerprint bump | `test_rk2_*` (2) |
| RK-8 | #47 | Read loops awaited callbacks inline (deadlock risk) | **Done** | `test_rk8_*` |
| (new) | #47 | Two kernel clients in one process sharing the kernel manager's `Session` lose each other's messages: a second `RemoteAppLink` on the same kernel broke the first (also on `main`) | **Done** (`own_session_client`) | `test_rk5_open_with_another_target_name_fails_at_once` checks the first link still works |
| #45 handler moves | #45 | Move long image-cube handlers off the event loop | **Not on this branch.** The decision on #45 is to measure first (row 3, deferred to late Jan or after this branch). See below. | - |

Suggested comment for #47: RK-2, RK-3, RK-4, RK-5, RK-6, RK-8 fixed on `transport-stability-01`
(see the ledger in `devel/notes/drs/review/`). Still open in #47: RK-7, RK-9, OPT-1 to OPT-5.

## Order they were done in

RK-3 + RK-4 (one theme: never die silently), RK-6, RK-5, then RK-2 + RK-8. The assessment's order.
RK-4's "fail what is waiting" uses a new `CommMgr.fail_inflight(error)`; RK-3's routing uses a new
`UNDECODABLE` flag in `CommMgr._route_message`. Those are the only changes outside `cubevis/remote/`.

## Behaviour changes a user can see

- A remote link that stops working (its read loop fails, iopub unreadable for 2 minutes, or the kernel
  closes the comm) now fails the waiting call at once, and every later one, with
  `RemoteKernelLostError` ("... Close this visplot and start it again."), instead of each call waiting
  out its own timeout (30 s to 600 s).
- `RemoteAppLink.open` against a kernel whose supervisor listens on another target name now fails at
  once with `RemoteLinkOpenError` instead of returning a link whose calls all time out.
- A reply that cannot be decoded (a type registered in the worker but not in the kernel, say) now
  answers its call with an error naming the message, and the context keeps working.
- Two contexts on one link now run calls in parallel, and `list_contexts`/`supervisor_info` answer
  while a long call runs.

## For #49 (Open another MS in a new tab)

- Remote: use a second **context on the same link** (`link.create_context()`), not a second link.
  With RK-2 a long render in one tab no longer holds the other. A second link to the same kernel with
  the *same* target name still takes over the kernel's one comm from the first (the "one P_local per
  kernel" design: `KernelCommTransport` replies on the comm opened last), so it is not an option
  without more work.
- Local: #45's handler moves are what matter there (one process, one event loop). They are not on
  this branch; per the decision on #45 they wait for the measurement step.

## Not verified here

- A real ssh-tunnelled kernel (sshpyk). Everything ran against a local `python3` kernel. Worth one
  remote visplot session (open, plot, flag, a second context if #49 is tried) before merging.
- Jupyter/Colab browser legs: untouched by design (the only shared code is `CommMgr`, and the two
  additions there are only reached by the remote transports).
