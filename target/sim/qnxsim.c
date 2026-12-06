/*
 * qnxsim — LINUX SIMULATION of QNX message passing for QNX-Twig.
 * See qnxsim.h for what is and is not emulated. NOT QNX.
 *
 * Transport: one AF_UNIX SOCK_SEQPACKET socket per connection, in the
 * abstract namespace ("\0qnxsim/<name>"), so a crashed server leaves nothing
 * behind. Every datagram is one frame: a header followed by the payload.
 */
#define _GNU_SOURCE
#include "qnxsim.h"

#undef timer_create
#undef timer_settime
#undef sched_curpriority

#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

struct qtime_entry qnxsim_qtime = { 1000000000ull };

enum { F_MSG = 1, F_PULSE = 2, F_REPLY = 3, F_ERROR = 4 };

typedef struct {
    uint32_t kind;
    int32_t  a, b, c;
    uint32_t len;
} frame_t;

#define MAXMSG     (64 * 1024)
#define MAXCONN    64
#define SCOID_BASE 0x40000

typedef struct {
    int   used;
    int   fd;
    int   side;          /* in-process side channel (timer pulses) */
    pid_t pid;
    uid_t uid;
    gid_t gid;
} conn_t;

static struct {
    pthread_mutex_t mu;
    int    listen_fd;
    int    chid;
    conn_t conn[MAXCONN];
    int    next;         /* round-robin start for fairness */
} CH = { PTHREAD_MUTEX_INITIALIZER, -1, 0, {{0}}, 0 };

static pthread_mutex_t coid_mu[256];
static pthread_once_t  coid_once = PTHREAD_ONCE_INIT;
static void coid_init(void) { for (int i = 0; i < 256; i++) pthread_mutex_init(&coid_mu[i], NULL); }

uint64_t ClockCycles(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static int addr_for(const char *name, struct sockaddr_un *a, socklen_t *len)
{
    memset(a, 0, sizeof *a);
    a->sun_family = AF_UNIX;
    int n = snprintf(a->sun_path + 1, sizeof a->sun_path - 1, "qnxsim/%s", name);
    if (n < 0 || (size_t)n >= sizeof a->sun_path - 1) { errno = ENAMETOOLONG; return -1; }
    *len = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + (size_t)n);
    return 0;
}

static int send_frame(int fd, uint32_t kind, int a, int b, int c, const void *p, size_t n, int flags)
{
    char buf[sizeof(frame_t) + MAXMSG];
    if (n > MAXMSG) { errno = EMSGSIZE; return -1; }
    frame_t f = { kind, a, b, c, (uint32_t)n };
    memcpy(buf, &f, sizeof f);
    if (n) memcpy(buf + sizeof f, p, n);
    ssize_t r;
    do r = send(fd, buf, sizeof f + n, flags | MSG_NOSIGNAL); while (r == -1 && errno == EINTR);
    return r == -1 ? -1 : 0;
}

static int self_priority(void)
{
    struct sched_param p;
    int pol;
    if (pthread_getschedparam(pthread_self(), &pol, &p) != 0) return 10;
    return p.sched_priority ? p.sched_priority : 10;
}

/* ---------------------------------------------------------- server side -- */

static int conn_add(int fd, int side, pid_t pid, uid_t uid, gid_t gid)
{
    for (int i = 0; i < MAXCONN; i++)
        if (!CH.conn[i].used) {
            CH.conn[i] = (conn_t){ 1, fd, side, pid, uid, gid };
            return i;
        }
    return -1;
}

static conn_t *conn_of(long scoid)
{
    long i = scoid - SCOID_BASE;
    if (i < 0 || i >= MAXCONN || !CH.conn[i].used) return NULL;
    return &CH.conn[i];
}

name_attach_t *name_attach(void *dpp, const char *path, unsigned flags)
{
    (void)dpp; (void)flags;
    if (CH.listen_fd != -1) { errno = EBUSY; return NULL; }
    struct sockaddr_un a;
    socklen_t len;
    if (addr_for(path, &a, &len) == -1) return NULL;
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    if (fd == -1) return NULL;
    if (bind(fd, (struct sockaddr *)&a, len) == -1 || listen(fd, 64) == -1) {
        int e = errno;
        close(fd);
        errno = e == EADDRINUSE ? EEXIST : e;
        return NULL;
    }
    name_attach_t *att = calloc(1, sizeof *att);
    if (!att) { close(fd); return NULL; }
    CH.listen_fd = fd;
    CH.chid = 1;
    att->chid = CH.chid;
    return att;
}

int name_detach(name_attach_t *att, unsigned flags)
{
    (void)flags;
    pthread_mutex_lock(&CH.mu);
    for (int i = 0; i < MAXCONN; i++)
        if (CH.conn[i].used) { close(CH.conn[i].fd); CH.conn[i].used = 0; }
    if (CH.listen_fd != -1) close(CH.listen_fd);
    CH.listen_fd = -1;
    pthread_mutex_unlock(&CH.mu);
    free(att);
    return 0;
}

rcvid_t MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info)
{
    if (chid != CH.chid || CH.listen_fd == -1) { errno = ESRCH; return -1; }
    static char buf[sizeof(frame_t) + MAXMSG];
    for (;;) {
        struct pollfd pf[MAXCONN + 1];
        int map[MAXCONN + 1], n = 0;
        pthread_mutex_lock(&CH.mu);
        pf[n].fd = CH.listen_fd; pf[n].events = POLLIN; map[n++] = -1;
        for (int k = 0; k < MAXCONN; k++) {
            int i = (CH.next + k) % MAXCONN;
            if (!CH.conn[i].used) continue;
            pf[n].fd = CH.conn[i].fd; pf[n].events = POLLIN; map[n++] = i;
        }
        pthread_mutex_unlock(&CH.mu);
        if (poll(pf, (nfds_t)n, -1) == -1) return -1;            /* EINTR included */

        if (pf[0].revents & POLLIN) {
            int fd = accept4(CH.listen_fd, NULL, NULL, SOCK_CLOEXEC);
            if (fd != -1) {
                struct ucred cr;
                socklen_t cl = sizeof cr;
                int okc = getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &cr, &cl) == 0;
                pthread_mutex_lock(&CH.mu);
                /* no credentials: (uid_t)-1, which no policy accepts */
                if (conn_add(fd, 0, okc ? cr.pid : 0, okc ? cr.uid : (uid_t)-1, okc ? cr.gid : (gid_t)-1) < 0)
                    close(fd);
                pthread_mutex_unlock(&CH.mu);
            }
            continue;
        }
        for (int k = 1; k < n; k++) {
            if (!pf[k].revents) continue;
            int i = map[k];
            conn_t *c = &CH.conn[i];
            CH.next = (i + 1) % MAXCONN;
            ssize_t r = recv(c->fd, buf, sizeof buf, MSG_DONTWAIT);
            if (r == -1 && (errno == EAGAIN || errno == EINTR)) continue;
            if (r <= 0) {
                /* Peer gone: QNX delivers _PULSE_CODE_DISCONNECT for the scoid. */
                pthread_mutex_lock(&CH.mu);
                close(c->fd);
                c->fd = -1;
                pthread_mutex_unlock(&CH.mu);
                struct _pulse *p = msg;
                memset(p, 0, sizeof *p);
                p->code = _PULSE_CODE_DISCONNECT;
                p->scoid = SCOID_BASE + i;
                if (c->side) c->used = 0;
                if (info) memset(info, 0, sizeof *info);
                return 0;
            }
            if ((size_t)r < sizeof(frame_t)) continue;
            frame_t f;
            memcpy(&f, buf, sizeof f);
            size_t len = (size_t)r - sizeof f;
            if (f.kind == F_PULSE) {
                if (bytes < sizeof(struct _pulse)) continue;
                struct _pulse *p = msg;
                memset(p, 0, sizeof *p);
                p->code = (int8_t)f.b;
                p->value.sival_int = f.c;
                p->scoid = SCOID_BASE + i;
                if (info) {
                    memset(info, 0, sizeof *info);
                    info->pid = c->pid;
                    info->scoid = SCOID_BASE + i;
                    info->priority = (int16_t)f.a;
                }
                return 0;
            }
            if (f.kind == F_MSG) {
                size_t m = len < bytes ? len : bytes;
                memcpy(msg, buf + sizeof f, m);
                if (info) {
                    memset(info, 0, sizeof *info);
                    info->pid = c->pid;
                    info->chid = chid;
                    info->scoid = SCOID_BASE + i;
                    info->priority = (int16_t)f.a;
                    info->msglen = (ssize_t)m;
                    info->srcmsglen = (ssize_t)len;
                    info->dstmsglen = (ssize_t)f.b;
                }
                return SCOID_BASE + i;
            }
        }
    }
}

int MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes)
{
    conn_t *c = conn_of(rcvid);
    if (!c || c->fd == -1) { errno = ESRCH; return -1; }
    return send_frame(c->fd, F_REPLY, (int)status, 0, 0, msg, bytes, 0);
}

int MsgError(rcvid_t rcvid, int err)
{
    conn_t *c = conn_of(rcvid);
    if (!c || c->fd == -1) { errno = ESRCH; return -1; }
    return send_frame(c->fd, F_ERROR, err, 0, 0, NULL, 0, 0);
}

int ConnectAttach(uint32_t nd, pid_t pid, int chid, unsigned index, int flags)
{
    (void)nd; (void)index; (void)flags;
    if ((pid != 0 && pid != getpid()) || chid != CH.chid) { errno = ESRCH; return -1; }
    int sv[2];
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, sv) == -1) return -1;
    pthread_mutex_lock(&CH.mu);
    int i = conn_add(sv[0], 1, getpid(), geteuid(), getegid());
    pthread_mutex_unlock(&CH.mu);
    if (i < 0) { close(sv[0]); close(sv[1]); errno = EAGAIN; return -1; }
    return sv[1];
}

int ConnectDetach(int coid)
{
    if (coid >= SCOID_BASE) {
        pthread_mutex_lock(&CH.mu);
        conn_t *c = conn_of(coid);
        if (c) {
            if (c->fd != -1) close(c->fd);
            c->used = 0;
        }
        pthread_mutex_unlock(&CH.mu);
        return c ? 0 : (errno = EINVAL, -1);
    }
    return close(coid);
}

/* ---------------------------------------------------------- client side -- */

int name_open(const char *name, int flags)
{
    (void)flags;
    struct sockaddr_un a;
    socklen_t len;
    if (addr_for(name, &a, &len) == -1) return -1;
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    if (fd == -1) return -1;
    if (connect(fd, (struct sockaddr *)&a, len) == -1) {
        close(fd);
        errno = ENOENT;
        return -1;
    }
    /* name_open() sends an _IO_CONNECT message that the server answers. */
    struct { uint16_t type, subtype; char pad[60]; } io = { _IO_CONNECT, 0, {0} };
    char r;
    if (MsgSend(fd, &io, sizeof io, &r, 0) == -1) { int e = errno; close(fd); errno = e; return -1; }
    return fd;
}

int name_close(int coid) { return close(coid); }

long MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes)
{
    pthread_once(&coid_once, coid_init);
    pthread_mutex_t *mu = &coid_mu[(unsigned)coid % 256u];
    static __thread char buf[sizeof(frame_t) + MAXMSG];
    pthread_mutex_lock(mu);
    if (send_frame(coid, F_MSG, self_priority(), (int)rbytes, 0, smsg, sbytes, 0) == -1) {
        pthread_mutex_unlock(mu);
        errno = (errno == EPIPE || errno == ECONNRESET || errno == ENOTCONN) ? ESRCH : errno;
        return -1;
    }
    ssize_t r;
    do r = recv(coid, buf, sizeof buf, 0); while (r == -1 && errno == EINTR);
    pthread_mutex_unlock(mu);
    if (r <= 0) { errno = ESRCH; return -1; }
    if ((size_t)r < sizeof(frame_t)) { errno = EBADMSG; return -1; }
    frame_t f;
    memcpy(&f, buf, sizeof f);
    if (f.kind == F_ERROR) { errno = f.a; return -1; }
    size_t len = (size_t)r - sizeof f, m = len < rbytes ? len : rbytes;
    if (m) memcpy(rmsg, buf + sizeof f, m);
    return f.a;
}

int MsgSendPulse(int coid, int priority, int code, int value)
{
    if (priority < 0) priority = self_priority();
    if (send_frame(coid, F_PULSE, priority, code, value, NULL, 0, MSG_DONTWAIT) == -1) {
        if (errno == EPIPE || errno == ECONNRESET || errno == ENOTCONN || errno == ECONNREFUSED) errno = ESRCH;
        return -1;
    }
    return 0;
}

/* ----------------------------------------------------- timers -> pulses -- */

typedef struct { int coid, prio, code, value; } pulse_ev_t;

void qnxsim_sigev_pulse(struct sigevent *e, int coid, int prio, int code, int value)
{
    memset(e, 0, sizeof *e);
    pulse_ev_t *p = malloc(sizeof *p);
    if (p) *p = (pulse_ev_t){ coid, prio, code, value };
    e->sigev_notify = SIGEV_PULSE;
    e->sigev_value.sival_ptr = p;
}

typedef struct {
    pthread_mutex_t mu;
    pthread_cond_t  cv;
    pulse_ev_t      ev;
    uint64_t        next_ns, interval_ns;
    unsigned        gen;
} simtimer_t;

static uint64_t mono_ns(void) { return ClockCycles(); }

static void *timer_thread(void *arg)
{
    simtimer_t *t = arg;
    pthread_mutex_lock(&t->mu);
    for (;;) {
        if (!t->next_ns) { pthread_cond_wait(&t->cv, &t->mu); continue; }
        uint64_t now = mono_ns();
        if (now < t->next_ns) {
            struct timespec ts = { (time_t)(t->next_ns / 1000000000ull), (long)(t->next_ns % 1000000000ull) };
            pthread_cond_timedwait(&t->cv, &t->mu, &ts);
            continue;
        }
        pulse_ev_t ev = t->ev;
        t->next_ns = t->interval_ns ? t->next_ns + t->interval_ns : 0;
        if (t->next_ns && t->next_ns < now) t->next_ns = now + t->interval_ns;   /* overrun: skip */
        pthread_mutex_unlock(&t->mu);
        MsgSendPulse(ev.coid, ev.prio, ev.code, ev.value);
        pthread_mutex_lock(&t->mu);
    }
    return NULL;
}

int qnxsim_timer_create(clockid_t clk, struct sigevent *e, timer_t *id)
{
    if (!e || e->sigev_notify != SIGEV_PULSE) return timer_create(clk, e, id);
    if (clk != CLOCK_MONOTONIC || !e->sigev_value.sival_ptr) { errno = EINVAL; return -1; }
    simtimer_t *t = calloc(1, sizeof *t);
    if (!t) return -1;
    pthread_mutex_init(&t->mu, NULL);
    pthread_condattr_t ca;
    pthread_condattr_init(&ca);
    pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
    pthread_cond_init(&t->cv, &ca);
    t->ev = *(pulse_ev_t *)e->sigev_value.sival_ptr;
    pthread_t th;
    if (pthread_create(&th, NULL, timer_thread, t) != 0) { free(t); errno = EAGAIN; return -1; }
    pthread_detach(th);
    *id = (timer_t)((uintptr_t)t | 1u);                  /* tag: sim timer */
    return 0;
}

int qnxsim_timer_settime(timer_t id, int flags, const struct itimerspec *v, struct itimerspec *o)
{
    if (!((uintptr_t)id & 1u)) return timer_settime(id, flags, v, o);
    simtimer_t *t = (simtimer_t *)((uintptr_t)id & ~(uintptr_t)1u);
    uint64_t val = (uint64_t)v->it_value.tv_sec * 1000000000ull + (uint64_t)v->it_value.tv_nsec;
    uint64_t itv = (uint64_t)v->it_interval.tv_sec * 1000000000ull + (uint64_t)v->it_interval.tv_nsec;
    if (o) memset(o, 0, sizeof *o);
    pthread_mutex_lock(&t->mu);
    t->interval_ns = itv;
    t->next_ns = val ? mono_ns() + val : 0;
    t->gen++;
    pthread_cond_signal(&t->cv);
    pthread_mutex_unlock(&t->mu);
    return 0;
}

int ConnectClientInfo(int scoid, struct _client_info *info, int ngroups)
{
    (void)ngroups;
    pthread_mutex_lock(&CH.mu);
    conn_t *c = conn_of(scoid);
    int ok = c && c->fd != -1;
    if (ok) {
        memset(info, 0, sizeof *info);
        info->pid = c->pid;
        info->cred.ruid = info->cred.euid = info->cred.suid = c->uid;
        info->cred.rgid = info->cred.egid = info->cred.sgid = c->gid;
    }
    pthread_mutex_unlock(&CH.mu);
    if (!ok) { errno = EINVAL; return -1; }
    return 0;
}

/* No kernel trace in the simulation: nothing is recorded (qnxsim.h). */
int TraceEvent(int cmd, ...)
{
    (void)cmd;
    return 0;
}
