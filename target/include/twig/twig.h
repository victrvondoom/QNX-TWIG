/*
 * QNX-Twig — live, guarded A/B experimentation for QNX 8.0 real-time loops.
 *
 * This header is the single contract between:
 *   - twigd      : the experiment/guardrail server (QNX message passing),
 *   - libtwig    : the client library linked into real-time applications,
 *   - twigctl    : the on-target control CLI.
 *
 * Flag state is published by twigd in a read-only shared-memory table guarded
 * by a seqlock; applications pick changes up only at cycle boundaries
 * ("safe points"), so a variant never changes in the middle of a cycle.
 * Timing telemetry flows back through a per-client shared-memory ring plus a
 * non-blocking pulse, so the real-time thread never blocks on twigd.
 */
#ifndef TWIG_TWIG_H
#define TWIG_TWIG_H

#include <stdatomic.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define TWIG_VERSION        "0.2.0"
#define TWIG_PROTO          2u
#define TWIG_DEFAULT_NAME   "twig"          /* name_attach() name and shm prefix */

#define TWIG_MAX_FLAGS      16
#define TWIG_MAX_CLIENTS    8
#define TWIG_MAX_APP_FLAGS  8
#define TWIG_KEY_MAX        24
#define TWIG_MAX_VARIANTS   4
#define TWIG_VNAME_MAX      16
#define TWIG_RING           16              /* telemetry windows per client */
#define TWIG_HIST_BUCKETS   64              /* log-linear latency histogram  */
#define TWIG_REASON_MAX     320

typedef enum { TWIG_BOOL = 1, TWIG_INT = 2, TWIG_ENUM = 3 } twig_type_t;

/* A flag declaration. The declaring application owns the schema: twigd rejects
 * any value outside it, whoever (operator, host tool, AI agent) asks. */
typedef struct {
    char    key[TWIG_KEY_MAX];
    int32_t type;                           /* twig_type_t                   */
    int32_t nvariants;                      /* TWIG_ENUM only                */
    int64_t min, max;                       /* TWIG_INT only                 */
    int64_t def;                            /* the declared safe value       */
    char    variants[TWIG_MAX_VARIANTS][TWIG_VNAME_MAX];
} twig_decl_t;

/* ---------------------------------------------------------------- shm ---- */

#define TWIG_TABLE_MAGIC 0x54574731u        /* "TWG1" */
#define TWIG_SLOT_MAGIC  0x54575331u        /* "TWS1" */

typedef struct {
    twig_decl_t decl;
    int64_t     value;
    uint32_t    owners;                     /* bitmask of client slots       */
    uint32_t    pad;
} twig_flag_t;

typedef struct {
    char     app[TWIG_KEY_MAX];
    int32_t  pid;
    uint32_t active;
    uint64_t period_ns;
    uint64_t budget_ns;
    uint32_t window_cycles;
    uint32_t guard_misses;                  /* effective deterministic guard for
                                               this client: the table guard, or
                                               the stricter warm-up guard while a
                                               non-default configuration is new */
} twig_client_info_t;

/* "/<name>" — written only by twigd, mapped read-only by everyone else. */
typedef struct {
    uint32_t            magic;
    uint32_t            proto;
    _Atomic uint32_t    seq;                /* seqlock: odd while writing    */
    uint32_t            gen;                /* bumps on every flag change    */
    uint32_t            nflags;
    uint32_t            guard_misses;       /* breach threshold per window
                                               (clients use clients[slot].guard_misses) */
    uint32_t            tick_us;            /* twigd heartbeat period        */
    uint32_t            pad0;
    _Atomic uint64_t    heartbeat_ns;       /* CLOCK_MONOTONIC, outside lock */
    twig_flag_t         flags[TWIG_MAX_FLAGS];
    twig_client_info_t  clients[TWIG_MAX_CLIENTS];
} twig_table_t;

typedef struct {
    _Atomic uint32_t seq;
    uint32_t id;                            /* window sequence number        */
    uint32_t gen;                           /* flag generation (pure window) */
    uint32_t cycles;
    uint32_t misses;                        /* cycles over budget            */
    uint32_t since_change;                  /* cycles since gen change, at start */
    uint64_t t_start_ns, t_end_ns;
    uint64_t sum_ns, max_ns;
    uint64_t first_miss_ns;                 /* 0 if none                     */
    double   metric_sum, metric_sumsq;
    uint32_t metric_n;
    uint32_t breach;                        /* closed early by guard breach  */
    uint32_t hist[TWIG_HIST_BUCKETS];
} twig_window_t;

/* "/<name>.s<slot>" — written by one client, read by twigd. A misbehaving
 * client can corrupt only its own telemetry, never the flag table. */
typedef struct {
    uint32_t         magic;
    _Atomic uint32_t head;                  /* windows published so far      */
    twig_window_t    ring[TWIG_RING];
} twig_slot_t;

/* ----------------------------------------------------------- messages ---- */

/* User message types must lie above _IO_MAX so twigd can tell them apart
 * from the _IO_CONNECT that name_open() sends. */
#define TWIG_MSG_BASE      0x5400u
enum {
    TWIG_MSG_REGISTER = TWIG_MSG_BASE + 1,
    TWIG_MSG_SET,
    TWIG_MSG_VALIDATE,
    TWIG_MSG_START,
    TWIG_MSG_ABORT,
    TWIG_MSG_CLEAR,
    TWIG_MSG_STATUS,
    TWIG_MSG_CONFIG                         /* key = parameter, value        */
};

/* Pulse codes (user range _PULSE_CODE_MINAVAIL.._PULSE_CODE_MAXAVAIL). */
enum {
    TWIG_PULSE_WINDOW = 1,                  /* value = slot                  */
    TWIG_PULSE_BREACH = 2,                  /* value = slot, urgent          */
    TWIG_PULSE_TICK   = 3                   /* twigd housekeeping timer      */
};

typedef struct { uint16_t type, subtype; } twig_hdr_t;

typedef struct {
    twig_hdr_t  hdr;
    uint32_t    proto;
    char        app[TWIG_KEY_MAX];
    uint64_t    period_ns;
    uint64_t    budget_ns;
    uint32_t    window_cycles;
    uint32_t    nflags;
    twig_decl_t decl[TWIG_MAX_APP_FLAGS];
} twig_msg_register_t;

typedef struct {
    int32_t status;                         /* 0 or errno                    */
    int32_t slot;
    int32_t index[TWIG_MAX_APP_FLAGS];      /* app flag i -> table index     */
    char    reason[TWIG_REASON_MAX];
} twig_reply_register_t;

/* Experiment specification. Admission control in twigd is the authority:
 * a spec is either accepted whole or rejected with every reason listed. */
typedef struct {
    char     id[TWIG_KEY_MAX];
    char     key[TWIG_KEY_MAX];
    int64_t  control;                       /* also the rollback target      */
    int64_t  treatment;
    uint32_t block_ms;                      /* switchback block length       */
    uint32_t blocks;                        /* even: paired randomisation    */
    uint32_t washout_cycles;                /* excluded from statistics only */
    uint32_t guard_misses;                  /* misses/window that trip       */
    uint64_t seed;
} twig_spec_t;

typedef struct {
    twig_hdr_t  hdr;
    char        key[TWIG_KEY_MAX];          /* SET / CLEAR / CONFIG          */
    int64_t     value;                      /* SET / CONFIG                  */
    twig_spec_t spec;                       /* VALIDATE / START; ABORT uses
                                               spec.id (if set) as the id the
                                               caller expects to abort       */
} twig_msg_cmd_t;

typedef struct {
    int32_t  status;                        /* 0 or errno                    */
    uint32_t gen;
    int32_t  exp_state;                     /* twig_exp_state_t              */
    uint32_t exp_block;
    uint32_t exp_blocks;
    uint32_t trips;
    char     exp_id[TWIG_KEY_MAX];
    char     reason[TWIG_REASON_MAX];       /* "; "-separated                */
    uint64_t ledger_seq;                    /* "seq" of the head event        */
    char     ledger_head[65];               /* current hash-chain head, hex:
                                               the host records it so the
                                               on-target log cannot be
                                               rewritten unnoticed later     */
    char     pad[7];
} twig_reply_cmd_t;

typedef enum {
    TWIG_EXP_IDLE = 0, TWIG_EXP_RUNNING, TWIG_EXP_DONE, TWIG_EXP_ABORTED
} twig_exp_state_t;

/* ------------------------------------------------------- client API ---- */

typedef struct twig twig_t;

typedef struct {
    const char       *app;                  /* [a-z0-9_.-], < TWIG_KEY_MAX   */
    uint64_t          period_ns;            /* loop period                   */
    uint64_t          budget_ns;            /* per-cycle compute deadline    */
    uint32_t          window_cycles;        /* telemetry window length       */
    uint32_t          nflags;
    const twig_decl_t *flags;
} twig_app_t;

/* Register with twigd (server name from $TWIG_NAME, default "twig").
 * Returns NULL with errno set on failure. Not real-time safe: call at init. */
twig_t *twig_open(const twig_app_t *app);
void    twig_close(twig_t *t);

/* Real-time safe (no blocking calls, bounded work). Call once per cycle. */
int     twig_cycle_begin(twig_t *t);        /* safe point; 1 if flags changed */
void    twig_cycle_end(twig_t *t);
void    twig_metric(twig_t *t, double v);   /* application quality sample    */
int64_t twig_get(const twig_t *t, unsigned app_flag);

/* Diagnostic, real-time safe: the generation twigd has published right now.
 * It can be ahead of twig_generation() until the next safe point; the
 * difference is how cycle-boundary correctness is shown, not assumed. */
uint32_t twig_published_generation(const twig_t *t);

/* 1 if twigd was lost and the client fell back to declared safe values. */
int     twig_orphaned(const twig_t *t);
uint32_t twig_generation(const twig_t *t);

/* Control-plane helpers (blocking MsgSend; not for the real-time thread). */
int twig_connect(const char *name);         /* returns coid or -1            */
int twig_command(int coid, const twig_msg_cmd_t *cmd, twig_reply_cmd_t *rep);

/* Shared helpers. */
unsigned twig_hist_bucket(uint64_t ns);
uint64_t twig_hist_upper_ns(unsigned bucket);
uint64_t twig_hist_quantile_ns(const uint32_t *hist, uint64_t count, double q);
int      twig_value_valid(const twig_decl_t *d, int64_t v);
uint64_t twig_now_ns(void);

#ifdef __cplusplus
}
#endif

#endif /* TWIG_TWIG_H */
