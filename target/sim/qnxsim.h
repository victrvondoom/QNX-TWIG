/*
 * qnxsim — LINUX SIMULATION of the handful of QNX Neutrino APIs QNX-Twig uses.
 *
 * THIS IS NOT QNX. It exists so that the unmodified target sources (twigd,
 * libtwig, twigctl, the demos and twigbench) can be compiled with gcc/clang
 * and exercised end to end on a Linux host or in CI. Every result produced
 * with it is labelled "linux-sim" and is never evidence of QNX behaviour:
 *
 *   - message passing is emulated over AF_UNIX SOCK_SEQPACKET sockets;
 *   - there is NO priority inheritance: sched_curpriority reports the
 *     thread's own priority, and pulses are not delivered in priority order;
 *   - ClockCycles() is CLOCK_MONOTONIC in nanoseconds (cycles_per_sec = 1e9);
 *   - timer pulses come from a helper thread, not the kernel;
 *   - there is NO kernel trace: TraceEvent() is a no-op.
 *
 * Only the subset of semantics twigd relies on is implemented. Build with
 * `make -C target PLATFORM=linux-sim`; the include path puts sim/include
 * first so <sys/neutrino.h> etc. resolve here.
 */
#ifndef QNXSIM_H
#define QNXSIM_H

#include <signal.h>
#include <stdint.h>
#include <sys/types.h>
#include <time.h>

#ifdef __cplusplus
extern "C" {
#endif

#define QNXSIM 1

#ifndef EOK
#define EOK 0
#endif

typedef long rcvid_t;

/* ------------------------------------------------------------- pulses ---- */
#define _PULSE_CODE_UNBLOCK     (-32)
#define _PULSE_CODE_DISCONNECT  (-33)
#define _PULSE_CODE_THREADDEATH (-34)
#define _PULSE_CODE_COIDDEATH   (-35)
#define _PULSE_CODE_MINAVAIL    0
#define _PULSE_CODE_MAXAVAIL    127

struct _pulse {
    uint16_t     type;
    uint16_t     subtype;
    int8_t       code;
    uint8_t      zero[3];
    union sigval value;
    int32_t      scoid;
};

struct _msg_info {
    uint32_t nd, srcnd;
    pid_t    pid;
    int32_t  tid;
    int32_t  chid;
    int32_t  scoid;
    int32_t  coid;
    int16_t  priority;
    int16_t  flags;
    ssize_t  msglen;      /* signed, as QNX's _Ssize64t: the -Wsign-compare */
    ssize_t  srcmsglen;   /* qcc reports in twigd shows up on the sim too  */
    ssize_t  dstmsglen;
};

/* QNX: ConnectClientInfo() fills the sender's credentials for a scoid. The
 * simulation takes them from SO_PEERCRED of the connection (euid/egid only;
 * supplementary groups are not reported, ngroups is 0). */
struct _cred_info {
    uid_t    ruid, euid, suid;
    gid_t    rgid, egid, sgid;
    uint32_t ngroups;
    gid_t    grouplist[8];
};
struct _client_info {
    uint32_t          nd;
    pid_t             pid;
    pid_t             sid;
    uint32_t          flags;
    struct _cred_info cred;
};
int ConnectClientInfo(int scoid, struct _client_info *info, int ngroups);

/* -------------------------------------------------------- resmgr ids ---- */
#define _IO_BASE    0x100
#define _IO_CONNECT 0x100
#define _IO_MAX     0x1FF

/* ---------------------------------------------------------- channels ---- */
#define _NTO_SIDE_CHANNEL         0x40000000
#define _NTO_CHF_DISCONNECT       0x0004
#define _NTO_CHF_COID_DISCONNECT  0x0040

typedef struct _name_attach {
    void *dpp;
    int   chid;
    int   mntid;
} name_attach_t;

name_attach_t *name_attach(void *dpp, const char *path, unsigned flags);
int  name_detach(name_attach_t *attach, unsigned flags);
int  name_open(const char *name, int flags);
int  name_close(int coid);

int  ConnectAttach(uint32_t nd, pid_t pid, int chid, unsigned index, int flags);
int  ConnectDetach(int coid);

long MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes);
rcvid_t MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info);
int  MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes);
int  MsgError(rcvid_t rcvid, int err);
int  MsgSendPulse(int coid, int priority, int code, int value);

/* ---------------------------------------------------- timers -> pulses ---- */
#define SIGEV_PULSE               0x5157   /* sim-private value */
#define SIGEV_PULSE_PRIO_INHERIT  (-1)

void qnxsim_sigev_pulse(struct sigevent *e, int coid, int prio, int code, int value);
#define SIGEV_PULSE_INIT(e, coid, prio, code, value) \
    qnxsim_sigev_pulse((e), (coid), (prio), (code), (value))

int qnxsim_timer_create(clockid_t clk, struct sigevent *e, timer_t *id);
int qnxsim_timer_settime(timer_t id, int flags, const struct itimerspec *v, struct itimerspec *o);
#define timer_create  qnxsim_timer_create
#define timer_settime qnxsim_timer_settime

/* ----------------------------------------------------------- clocks ---- */
uint64_t ClockCycles(void);

struct qtime_entry { uint64_t cycles_per_sec; };
extern struct qtime_entry qnxsim_qtime;
#define SYSPAGE_ENTRY(x) (&qnxsim_##x)

/* ------------------------------------------------------ kernel trace ---- */
/* QNX: TraceEvent() controls the instrumented kernel's event trace, and
 * _NTO_TRACE_INSERTUSRSTREVENT inserts a user string event into it. The
 * simulation has no kernel trace: TraceEvent() is a no-op that returns 0 and
 * records nothing, so no "trace" can ever be produced on linux-sim. The
 * values below are the simulation's own (real ones: the QNX SDP's
 * <sys/trace.h>); a user event code range is kept so the compile-time check
 * in libtwig has something to check against. */
#define _NTO_TRACE_INSERTUSRSTREVENT  0x5157   /* sim-private value */
#define _NTO_TRACE_USERFIRST          0
#define _NTO_TRACE_USERLAST           1023     /* sim-private value */
int TraceEvent(int cmd, ...);

/* No priority inheritance in the simulation: the "current" priority is the
 * thread's own scheduling priority. */
#define sched_curpriority sched_priority

#ifdef __cplusplus
}
#endif
#endif
