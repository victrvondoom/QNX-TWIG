/*
 * twig/trace.h — QNX kernel-trace markers written by libtwig and twigd.
 *
 * When a deadline miss is detected, or a rollback is decided or completes,
 * QNX-Twig inserts one user STRING event into the QNX kernel trace with
 *
 *     TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, code, "twig ...");
 *
 * so a trace captured with `tracelogger` (and printed with `traceprinter`)
 * shows the miss next to the scheduling events that caused it. The host
 * parser (host/twig/kev.py, `python3 -m twig why`) finds these markers and
 * attributes the missed cycle to the threads that ran instead of the loop.
 *
 * QNX 8.0 documentation relied on (qnx.com/developers/docs/8.0):
 *   - TraceEvent() (com.qnx.doc.neutrino.lib_ref/topic/t/traceevent.html):
 *     #include <sys/neutrino.h> and <sys/trace.h>;
 *     TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, int event, const char *str)
 *     "adds a user string event containing the null-terminated string";
 *     event must be in _NTO_TRACE_USERFIRST.._NTO_TRACE_USERLAST; user
 *     events "do not require the PROCMGR_AID_TRACE ability".
 *   - User class (com.qnx.doc.sat/topic/events_User_class.html): the
 *     traceprinter label is USREVENT followed by the event code.
 *   - Proactive tracing (com.qnx.doc.neutrino.sys_arch/topic/trace_PROACTIVE.html):
 *     traceprinter prints a string event as
 *         t:0x38ea7cb0 CPU:00 USREVENT:EVENT:12 STR:"My Event"
 *
 * The numeric values of _NTO_TRACE_USERFIRST/_NTO_TRACE_USERLAST are not
 * stated in those pages. Instead of assuming them, twig.c checks the codes
 * below against the SDP's own <sys/trace.h> with a _Static_assert, so a qcc
 * build fails loudly if a code is outside the user range.
 *
 * Cost: the markers are emitted only on the miss / rollback paths, never on
 * a cycle that meets its deadline. Under linux-sim TraceEvent() is a no-op
 * stub (target/sim): there is no kernel trace to write to.
 *
 * Every string starts with "twig " followed by a verb and space-separated
 * key=value pairs. Values never contain spaces (app names and flag keys are
 * validated identifiers). The fields are the contract with host/twig/kev.py.
 */
#ifndef TWIG_TRACE_H
#define TWIG_TRACE_H

/* User event codes (class _NTO_TRACE_USER). */
#define TWIG_TRACE_MISS      410   /* a cycle missed its deadline (libtwig, loop thread) */
#define TWIG_TRACE_ROLLBACK  411   /* twigd decided a rollback; carries the ledger seq    */
#define TWIG_TRACE_APPLIED   412   /* first window running the safe values (twigd)        */
#define TWIG_TRACE_FIRST     TWIG_TRACE_MISS
#define TWIG_TRACE_LAST      TWIG_TRACE_APPLIED

#define TWIG_TRACE_STR_MAX   256

/* The markers are compiled in only when <sys/trace.h> provides the names they
 * need. If an SDP lacks one, the markers compile away (TWIG_HAVE_KTRACE 0)
 * instead of breaking the target build: TWIG then runs exactly as before,
 * without kernel-trace markers. Include <sys/trace.h> before this test. */
#if defined(_NTO_TRACE_INSERTUSRSTREVENT) && defined(_NTO_TRACE_USERFIRST) && defined(_NTO_TRACE_USERLAST)
#define TWIG_HAVE_KTRACE 1
#else
#define TWIG_HAVE_KTRACE 0
#endif

/* Emitted by the real-time thread itself, right after twig_cycle_end()
 * measured the overrun, so the trace's current thread on that CPU is the
 * loop. The missed cycle ran over [t - dur_ns, t] (t = this event's time,
 * both from ClockCycles()). win = the telemetry window id this cycle belongs
 * to (the ledger "window" event with the same app and id); cyc = cycle index
 * in that window, 1-based; prio = the loop's scheduling priority. */
#define TWIG_TRACE_FMT_MISS \
    "twig miss app=%s win=%u cyc=%u gen=%u dur_ns=%llu budget_ns=%llu prio=%d"

/* Emitted by twigd right after the ledger line was written: seq and the
 * first 16 hex digits of its chain hash h name that exact ledger line. */
#define TWIG_TRACE_FMT_ROLLBACK \
    "twig rollback app=%s key=%s from=%lld to=%lld mode=%s win=%u gen=%u seq=%llu h=%.16s"

#define TWIG_TRACE_FMT_APPLIED \
    "twig applied app=%s gen=%u latency_us=%llu seq=%llu h=%.16s"

#endif
