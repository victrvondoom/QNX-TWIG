/*
 * twigctl — on-target control CLI for twigd. Prints one JSON object per
 * invocation so that host tooling can drive it over ssh.
 *
 *   twigctl flags | clients | status | abort [ID]
 *   twigctl set KEY VALUE
 *   twigctl clear KEY
 *   twigctl config guard_misses|tick_ms|tail_risk_ppm|tail_min_windows|tail_k_milli|warmup_guard|miss_budget VALUE
 *   twigctl watch [EVENT ...]                      (live event stream)
 *   twigctl validate|start KEY CONTROL TREATMENT [id=] [block_ms=] [blocks=]
 *                                                [washout=] [guard=] [seed=]
 * VALUE/CONTROL/TREATMENT accept enum variant names, true/false, or integers.
 */
#include <twig/twig.h>

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

static const char *server_name(void)
{
    const char *n = getenv("TWIG_NAME");
    return n && *n ? n : TWIG_DEFAULT_NAME;
}

static int snapshot(twig_table_t *out)
{
    char shm[64];
    snprintf(shm, sizeof shm, "/%s", server_name());
    int fd = shm_open(shm, O_RDONLY, 0);
    if (fd == -1) return -1;
    const twig_table_t *t = mmap(NULL, sizeof *t, PROT_READ, MAP_SHARED, fd, 0);
    close(fd);
    if (t == MAP_FAILED) return -1;
    int ok = -1;
    for (int i = 0; i < 1000 && ok; i++) {
        uint32_t s1 = atomic_load_explicit(&((twig_table_t *)t)->seq, memory_order_acquire);
        if (s1 & 1u) continue;
        memcpy(out, t, sizeof *out);
        atomic_thread_fence(memory_order_acquire);
        if (atomic_load_explicit(&((twig_table_t *)t)->seq, memory_order_relaxed) == s1) ok = 0;
    }
    munmap((void *)t, sizeof *t);
    if (ok == 0 && out->magic != TWIG_TABLE_MAGIC) { errno = EPROTO; return -1; }
    return ok;
}

static const twig_flag_t *flag_by_key(const twig_table_t *t, const char *key)
{
    for (uint32_t i = 0; i < t->nflags; i++)
        if (strncmp(t->flags[i].decl.key, key, TWIG_KEY_MAX) == 0) return &t->flags[i];
    return NULL;
}

static int parse_value(const twig_decl_t *d, const char *s, int64_t *v)
{
    if (d->type == TWIG_ENUM)
        for (int i = 0; i < d->nvariants; i++)
            if (strncmp(d->variants[i], s, TWIG_VNAME_MAX) == 0) { *v = i; return 0; }
    if (d->type == TWIG_BOOL) {
        if (!strcmp(s, "true") || !strcmp(s, "on"))  { *v = 1; return 0; }
        if (!strcmp(s, "false") || !strcmp(s, "off")) { *v = 0; return 0; }
    }
    char *end;
    errno = 0;
    long long x = strtoll(s, &end, 10);
    if (errno || end == s || *end) return -1;
    *v = x;
    return 0;
}

static const char *type_name(int t)
{
    return t == TWIG_BOOL ? "bool" : t == TWIG_INT ? "int" : t == TWIG_ENUM ? "enum" : "?";
}

static void json_reason(const char *r)
{
    /* reasons are "; "-separated and contain no quotes or backslashes */
    printf("\"reasons\":[");
    const char *p = r;
    int first = 1;
    while (*p) {
        const char *q = strstr(p, "; ");
        size_t n = q ? (size_t)(q - p) : strlen(p);
        printf("%s\"%.*s\"", first ? "" : ",", (int)n, p);
        first = 0;
        p += n + (q ? 2 : 0);
    }
    printf("]");
}

static int cmd_flags(void)
{
    twig_table_t t;
    if (snapshot(&t)) { printf("{\"ok\":false,\"error\":\"twigd not running: %s\"}\n", strerror(errno)); return 1; }
    printf("{\"ok\":true,\"gen\":%u,\"guard_misses\":%u,\"tick_us\":%u,\"flags\":[",
           t.gen, t.guard_misses, t.tick_us);
    for (uint32_t i = 0; i < t.nflags; i++) {
        const twig_decl_t *d = &t.flags[i].decl;
        printf("%s{\"key\":\"%s\",\"type\":\"%s\",\"value\":%" PRId64 ",\"default\":%" PRId64
               ",\"owners\":%u", i ? "," : "", d->key, type_name(d->type), t.flags[i].value,
               d->def, t.flags[i].owners);
        if (d->type == TWIG_INT) printf(",\"min\":%" PRId64 ",\"max\":%" PRId64, d->min, d->max);
        if (d->type == TWIG_ENUM) {
            printf(",\"variants\":[");
            for (int v = 0; v < d->nvariants; v++) printf("%s\"%s\"", v ? "," : "", d->variants[v]);
            printf("]");
        }
        printf("}");
    }
    printf("]}\n");
    return 0;
}

static int cmd_clients(void)
{
    twig_table_t t;
    if (snapshot(&t)) { printf("{\"ok\":false,\"error\":\"twigd not running\"}\n"); return 1; }
    printf("{\"ok\":true,\"clients\":[");
    int first = 1;
    for (int i = 0; i < TWIG_MAX_CLIENTS; i++) {
        const twig_client_info_t *c = &t.clients[i];
        if (!c->active) continue;
        printf("%s{\"slot\":%d,\"app\":\"%s\",\"pid\":%d,\"period_ns\":%" PRIu64
               ",\"budget_ns\":%" PRIu64 ",\"window_cycles\":%u,\"guard_misses\":%u}",
               first ? "" : ",", i, c->app, c->pid, c->period_ns, c->budget_ns, c->window_cycles,
               c->guard_misses);
        first = 0;
    }
    printf("]}\n");
    return 0;
}

static const char *state_name(int s)
{
    static const char *n[] = { "idle", "running", "done", "aborted" };
    return s >= 0 && s <= 3 ? n[s] : "?";
}

static int send_cmd(twig_msg_cmd_t *m)
{
    int coid = twig_connect(NULL);
    if (coid == -1) { printf("{\"ok\":false,\"error\":\"cannot reach twigd: %s\"}\n", strerror(errno)); return 1; }
    twig_reply_cmd_t r;
    int rc = twig_command(coid, m, &r);
    if (rc == -1 && r.status == 0) {
        printf("{\"ok\":false,\"error\":\"MsgSend: %s\"}\n", strerror(errno));
        return 1;
    }
    r.ledger_head[64] = 0;
    printf("{\"ok\":%s,\"gen\":%u,\"exp\":{\"id\":\"%s\",\"state\":\"%s\",\"block\":%u,\"blocks\":%u,\"trips\":%u},"
           "\"ledger\":{\"seq\":%" PRIu64 ",\"head\":\"%s\"}",
           rc == 0 ? "true" : "false", r.gen, r.exp_id, state_name(r.exp_state),
           r.exp_block, r.exp_blocks, r.trips, r.ledger_seq, r.ledger_head);
    if (r.reason[0]) { printf(","); json_reason(r.reason); }
    printf("}\n");
    return rc == 0 ? 0 : 1;
}

/* Follow twigd's event log live ($TWIG_EVENTS, default
 * /tmp/twig-events.jsonl), optionally keeping only the given event types. */
static int cmd_watch(int n, char **types)
{
    const char *path = getenv("TWIG_EVENTS");
    if (!path || !*path) path = "/tmp/twig-events.jsonl";
    FILE *f = fopen(path, "r");
    if (!f) { printf("{\"ok\":false,\"error\":\"%s: %s\"}\n", path, strerror(errno)); return 1; }
    fseek(f, 0, SEEK_END);
    char line[2048], pat[64];
    for (;;) {
        if (!fgets(line, sizeof line, f)) {
            clearerr(f);
            struct timespec ts = { 0, 100000000L };
            nanosleep(&ts, NULL);
            continue;
        }
        int keep = n == 0;
        for (int i = 0; i < n && !keep; i++) {
            snprintf(pat, sizeof pat, "\"ev\":\"%s\"", types[i]);
            keep = strstr(line, pat) != NULL;
        }
        if (keep) { fputs(line, stdout); fflush(stdout); }
    }
}

static int usage(void)
{
    fprintf(stderr,
        "usage: twigctl flags|clients|status|abort [ID]\n"
        "       twigctl set KEY VALUE | clear KEY\n"
        "       twigctl config guard_misses|tick_ms|tail_risk_ppm|tail_min_windows|tail_k_milli|warmup_guard|miss_budget VALUE\n"
        "       twigctl watch [EVENT ...] | wait MS\n"
        "       twigctl validate|start KEY CONTROL TREATMENT [id=exp] [block_ms=500]\n"
        "               [blocks=20] [washout=25] [guard=3] [seed=1]\n");
    return 2;
}

int main(int argc, char **argv)
{
    if (argc < 2) return usage();
    const char *c = argv[1];
    if (!strcmp(c, "flags"))   return cmd_flags();
    if (!strcmp(c, "clients")) return cmd_clients();
    if (!strcmp(c, "watch"))   return cmd_watch(argc - 2, argv + 2);
    if (!strcmp(c, "wait") && argc == 3) {          /* portable sub-second sleep for scripts */
        long ms = atol(argv[2]);
        struct timespec ts = { ms / 1000, (ms % 1000) * 1000000L };
        while (nanosleep(&ts, &ts) == -1 && errno == EINTR) {}
        return 0;
    }

    twig_msg_cmd_t m;
    memset(&m, 0, sizeof m);
    if (!strcmp(c, "status")) { m.hdr.type = TWIG_MSG_STATUS; return send_cmd(&m); }
    if (!strcmp(c, "abort")) {
        m.hdr.type = TWIG_MSG_ABORT;
        if (argc > 2) snprintf(m.spec.id, sizeof m.spec.id, "%s", argv[2]);  /* bind to this id */
        return send_cmd(&m);
    }
    if (argc < 3) return usage();
    snprintf(m.key, sizeof m.key, "%s", argv[2]);
    if (!strcmp(c, "clear")) { m.hdr.type = TWIG_MSG_CLEAR; return send_cmd(&m); }
    if (!strcmp(c, "config")) {
        char *end;
        if (argc != 4) return usage();
        m.value = strtoll(argv[3], &end, 10);
        if (*end) { printf("{\"ok\":false,\"error\":\"bad value\"}\n"); return 1; }
        m.hdr.type = TWIG_MSG_CONFIG;
        return send_cmd(&m);
    }

    twig_table_t t;
    if (snapshot(&t)) { printf("{\"ok\":false,\"error\":\"twigd not running\"}\n"); return 1; }
    const twig_flag_t *f = flag_by_key(&t, argv[2]);
    if (!f) { printf("{\"ok\":false,\"error\":\"unknown flag %s\"}\n", argv[2]); return 1; }

    if (!strcmp(c, "set")) {
        if (argc != 4) return usage();
        if (parse_value(&f->decl, argv[3], &m.value)) {
            printf("{\"ok\":false,\"error\":\"bad value\"}\n"); return 1;
        }
        m.hdr.type = TWIG_MSG_SET;
        return send_cmd(&m);
    }
    if (!strcmp(c, "validate") || !strcmp(c, "start")) {
        if (argc < 5) return usage();
        twig_spec_t *s = &m.spec;
        snprintf(s->key, sizeof s->key, "%s", argv[2]);
        snprintf(s->id, sizeof s->id, "exp");
        s->block_ms = 500; s->blocks = 20; s->washout_cycles = 25; s->guard_misses = 3; s->seed = 1;
        if (parse_value(&f->decl, argv[3], &s->control) ||
            parse_value(&f->decl, argv[4], &s->treatment)) {
            printf("{\"ok\":false,\"error\":\"bad control/treatment value\"}\n"); return 1;
        }
        for (int i = 5; i < argc; i++) {
            char *eq = strchr(argv[i], '=');
            if (!eq) return usage();
            *eq++ = 0;
            unsigned long long v = strtoull(eq, NULL, 10);
            if      (!strcmp(argv[i], "id"))       snprintf(s->id, sizeof s->id, "%s", eq);
            else if (!strcmp(argv[i], "block_ms")) s->block_ms = (uint32_t)v;
            else if (!strcmp(argv[i], "blocks"))   s->blocks = (uint32_t)v;
            else if (!strcmp(argv[i], "washout"))  s->washout_cycles = (uint32_t)v;
            else if (!strcmp(argv[i], "guard"))    s->guard_misses = (uint32_t)v;
            else if (!strcmp(argv[i], "seed"))     s->seed = v;
            else return usage();
        }
        m.hdr.type = !strcmp(c, "start") ? TWIG_MSG_START : TWIG_MSG_VALIDATE;
        return send_cmd(&m);
    }
    return usage();
}
