# QNX timing and scheduling

## clockcycles: High-resolution timing with ClockCycles()
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/clockcycles.html
ClockCycles() returns a free-running 64-bit cycle counter. Convert to time with SYSPAGE_ENTRY(qtime)->cycles_per_sec from <sys/syspage.h>. It is cheap enough to bracket every iteration of a control loop. Use CLOCK_MONOTONIC with clock_gettime() for timestamps that must be compared across processes.

## timer-pulse: Periodic timers that deliver pulses
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/t/timer_create.html
A server can turn time into messages: create a side-channel connection to its own channel, fill a struct sigevent with SIGEV_PULSE_INIT(&ev, coid, priority, code, value), call timer_create(CLOCK_MONOTONIC, &ev, &timerid) and arm it with timer_settime(). Each expiry arrives as a pulse in the same MsgReceive loop as client requests, so timeouts and requests are handled by one thread without locks.

## sched-fifo: Real-time scheduling policies
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/kernel_Scheduling_policies.html
QNX schedules threads by priority, preemptively. Under SCHED_FIFO a thread runs until it blocks or a higher-priority thread becomes ready; SCHED_RR adds a timeslice among equal priorities. Set a thread's policy and priority with pthread_setschedparam(). A periodic control loop typically sleeps with clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL) so that period errors do not accumulate.

## deadline-miss: Deadline misses and what to look at
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/kernel_Scheduling_policies.html
A cycle that exceeds its compute budget usually means the variant does more work per cycle (algorithmic cost), the thread was preempted by higher-priority work, or it blocked (I/O, mutex, synchronous message to a slower server). Check the loop's priority and policy, avoid blocking calls in the loop, move notifications to pulses, and measure per-cycle cost with ClockCycles(). The QNX System Profiler and kernel event trace show preemption and blocking.

## shm: Shared memory
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/s/shm_open.html
shm_open(), ftruncate() and mmap() give processes a shared region. Map it PROT_READ in processes that must not modify it, so a faulty client cannot corrupt shared state. Coordinate a single writer and many readers with a sequence counter (seqlock) instead of a lock when readers must never block.
