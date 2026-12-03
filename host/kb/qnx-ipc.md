# QNX Neutrino message passing

## msg-passing: Synchronous message passing (MsgSend, MsgReceive, MsgReply)
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/ipc_Message_passing.html
QNX Neutrino IPC is synchronous. A client calls MsgSend(coid, smsg, sbytes, rmsg, rbytes) and stays blocked (SEND-blocked, then REPLY-blocked) until the server answers. A server thread calls MsgReceive(chid, msg, bytes, info) on a channel; it returns a receive id (rcvid) for a message, or 0 for a pulse. The server answers with MsgReply(rcvid, status, msg, bytes) or fails the request with MsgError(rcvid, errno). Data is copied directly between address spaces by the kernel. A single-threaded server that owns its state needs no locks because every request is serialised through MsgReceive.

## channels-connections: Channels and connections
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/channelcreate.html
A server creates a channel with ChannelCreate(flags) and receives on its chid. A client attaches a connection with ConnectAttach(nd, pid, chid, index, flags) and sends on the returned coid. Passing _NTO_SIDE_CHANNEL as the index keeps the coid out of the file-descriptor space; it is the usual choice for connections a process makes to its own channel, for example for timer pulses. ConnectDetach(coid) releases a connection.

## name-attach: Finding a server by name (name_attach, name_open)
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/n/name_attach.html
name_attach(NULL, "name", 0) creates a channel and registers a name under /dev/name/local; it returns a name_attach_t whose chid field is the channel to receive on. Clients call name_open("name", 0) to get a coid. name_open() sends an _IO_CONNECT message, so a server built on name_attach must reply EOK to messages whose type is _IO_CONNECT and should reject other I/O messages (types between _IO_BASE and _IO_MAX) with MsgError(ENOSYS). Application message types should therefore be chosen above _IO_MAX. A server receives a _PULSE_CODE_DISCONNECT pulse when a client's connections go away (for example the client died) and must call ConnectDetach(pulse.scoid) to release the server connection.

## pulses: Pulses — non-blocking notifications
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgsendpulse.html
A pulse is a tiny, non-blocking message: MsgSendPulse(coid, priority, code, value) queues it and returns without waiting for the server. The server receives it through MsgReceive, which returns 0 and fills a struct _pulse with code, value (union sigval) and scoid. User pulse codes range from _PULSE_CODE_MINAVAIL to _PULSE_CODE_MAXAVAIL; negative codes are reserved for the kernel (for example _PULSE_CODE_DISCONNECT, _PULSE_CODE_UNBLOCK). Pulses are the right tool when a real-time thread must notify a server but must never block on it.

## priority-inheritance: Priority inheritance through messages and pulses
Source: https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/ipc_Priority_inheritance_messages.html
When a server receives a message, the receiving thread runs at the priority of the client that sent it (unless the channel was created with _NTO_CHF_FIXED_PRIORITY). Pulses carry a priority too and the receiving thread adopts it. This prevents priority inversion: work done on behalf of a high-priority control loop runs at that loop's priority even inside a normal-priority server. struct sched_param's sched_curpriority field reports a thread's current, possibly inherited, priority.
