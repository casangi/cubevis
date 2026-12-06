/**
 * Transport Implementations for TypeScript
 * 
 * These are imported and used by CommMgr in comm_bokeh_models.ts
 * They handle the actual communication with Python backend.
 */
import { CommMgr } from "./comm_mgr"
import { serialize, deserialize } from "../util/conversions"
import * as find from "../util/find"

/**
 * Global window extensions for Colab and Jupyter
 */
declare global {
    interface Window {
        google?: {
            colab?: {
                kernel?: {
                    comms?: {
                        open: (target: string, data: any) => Promise<any>
                        registerTarget: (target: string, handler: (comm: any, msg: any) => void) => void
                    }
                }
            }
        }
        Jupyter?: any
        jupyterapp?: any
        IPython?: any
    }
}

//let MESSAGE_COUNTER = 0;

// ============================================================================
// Transport Base Interface
// ============================================================================

/**
 * Abstract base interface for communication transports.
 */
export interface TransportBase {
    /**
     * Connect and initialize the transport.
     * Performs any necessary handshaking.
     */
    connect(): Promise<void>
    
    /**
     * Send a message through this transport.
     */
    send(message: any): void
    
    /**
     * Set callback for incoming messages.
     */
    setMessageCallback(callback: (msg: any) => void): void
    
    /**
     * Run the transport event loop.
     * 
     * For WebSocket: processes incoming messages via iteration
     * For Colab/Jupyter: keeps event loop alive for callbacks
     * 
     * Blocks until connection closes or shutdown requested.
     */
    run(): Promise<void>

    /**
     * Close the transport connection.
     */
    close(): void
    
    /**
     * Check if transport is currently connected.
     */
    isConnected(): boolean
}

// ============================================================================
// WebSocket Transport
// ============================================================================

/**
 * WebSocket-based transport with unified interface.
 * 
 * This transport handles:
 * - Initial handshaking (validate frontend/backend)
 * - Event loop (listening for messages)
 * - Connection lifecycle
 * 
 * Usage (same as Colab/Jupyter):
 *     const transport = new WebSocketTransport(comm_mgr_id, address)
 *     transport.setMessageCallback(routeMessage)
 *     await transport.connect()  // Performs handshake
 *     await transport.run()      // Runs until connection closes
 */
// WebSocket close code Python uses for a page another page has taken the
// session from: SUPERSEDED_CLOSE_CODE in cubevis/bokeh/transport/_comm_mgr.py.
export const SUPERSEDED_CLOSE_CODE = 4001
// WebSocket close code for a page that belongs to a different session:
// REFUSED_CLOSE_CODE in cubevis/bokeh/transport/_low_level_transport.py.
// Python sends `__refused__` first; either one stops this page reconnecting.
export const REFUSED_CLOSE_CODE = 4002
// Python ended the session (2026-12-04): ENDED_CLOSE_CODE in
// cubevis/bokeh/transport/_low_level_transport.py, after an `__ended__`
// message.  1001 (going away) is what its server sends every open socket
// when it shuts down (websockets' Server.close: a Done, Ctrl-C, the task
// returning), so it means the same when Python sends it.
export const ENDED_CLOSE_CODE = 4003
// A connection attempt that fails this soon, before the socket opened, was
// refused (connect(), 2026-12-05).
export const REFUSED_WITHIN_MS = 1000
const GOING_AWAY = 1001

export class WebSocketTransport implements TransportBase {
    private websocket?: WebSocket
    private onMessageCallback?: (msg: any) => void
    private connected: boolean = false
    private initialized: boolean = false

    // ----------------------------------------------------------------------
    // Liveness detection
    //
    // A suspended laptop leaves a half-open socket behind: readyState stays
    // OPEN and onclose never fires, sometimes for minutes, until a write
    // finally provokes an RST. Browsers cannot send WebSocket ping frames from
    // JavaScript, so we use an application-level ping which Python answers with
    // __pong__ (see WebSocketTransport.run in _low_level_transport.py).
    // ----------------------------------------------------------------------
    private heartbeatIntervalMs: number = 15000   // how often to ping an idle socket
    private heartbeatTimeoutMs:  number = 10000   // deadline for a routine pong
    private wakeProbeTimeoutMs:  number = 3000    // deadline for a post-wake pong
    private connectTimeoutMs:    number = 10000   // deadline for the initial open
    private heartbeatTimer?: number
    private pongTimer?: number
    private heartbeatSeq: number = 0
    // Missed pongs in a row (HB-1): while a request awaits its reply, Python
    // may be busy in a handler that holds its event loop, which also holds
    // its pongs.  Then the socket is declared dead only after
    // MISSED_PONGS_WHILE_BUSY misses in a row (about 23 s after a wake probe,
    // instead of 3 s); with nothing in flight, after one, as before.
    private missedPongs: number = 0
    private static readonly MISSED_PONGS_WHILE_BUSY = 3
    // Frames received from Python, of any kind (pongs included): the CommMgr
    // re-ask's evidence that Python is alive (REASK_LIVENESS_TICKS).
    liveness: number = 0
    private runResolve?: () => void
    private wakeListenersAttached: boolean = false
    // Set on pagehide: a 1001 then is this page leaving, not Python
    // ending the session (onclose, 2026-12-04).
    private pageLeaving: boolean = false

    constructor(
        private comm_mgr: CommMgr,
        private address: [string, number],
        // True when the page is taking the session back on purpose ("Use
        // this tab"); sent in the handshake.  An automatic reconnect of a
        // page another tab has superseded is turned away by Python.
        private claim: boolean = false
    ) { }
    
    setMessageCallback(callback: (msg: any) => void): void {
        this.onMessageCallback = callback
    }
    
    async connect(): Promise<void> {
        const [host, port] = this.address
        // WS-6: a page served over https may only open wss:// (a ws:// socket
        // is blocked as mixed content).  The Python side serves plain ws, so
        // an https page needs a proxy that terminates TLS in front of it;
        // file:// and http:// pages keep ws://.
        const scheme = (typeof window !== 'undefined' && window.location?.protocol === 'https:') ? 'wss' : 'ws'
        const ws_address = `${scheme}://${host}:${port}`
        
        return new Promise((resolve, reject) => {
            if (this.websocket !== undefined) {
                this.websocket.close()
            }

            // Guard every exit path: without this the "error" listener below
            // can reject a promise that onopen already resolved, and a late
            // error on a superseded socket can fail a healthy reconnect.
            let settled = false
            const settleResolve = () => { if (!settled) { settled = true; resolve() } }
            const settleReject  = (e: any) => { if (!settled) { settled = true; reject(e) } }

            this.websocket = new WebSocket(ws_address)
            this.websocket.binaryType = "arraybuffer"
            const started = Date.now()

            const onConnectError = (e: Event) => {
                console.error('WebSocket error encountered:', e)
                const err: any = new Error('WebSocket connection failed')
                // Refused (2026-12-05): an error before the socket opened,
                // within REFUSED_WITHIN_MS.  On 127.0.0.1 that means nothing
                // listens on the port -- the Python is gone.  A Python that is
                // alive but busy (its loop blocked) still listens: the attempt
                // stays pending until connectTimeoutMs and is not refused, and
                // loopback does not go over the network.  Measured from a
                // file:// tab: nothing listening fails in 3-7 ms; a blocked
                // loop or an unanswered handshake is still pending at 8 s.
                err.refused = !this.connected && (Date.now() - started) < REFUSED_WITHIN_MS
                settleReject(err)
            }
            this.websocket.addEventListener("error", onConnectError)

            // Don't set onmessage here - that's for run()

            this.websocket.onopen = async () => {
                console.debug("WebSocket connected, performing handshake...")
                this.connected = true

                try {
                    await this.performHandshake()
                    console.log("WebSocket handshake complete")
                    this.websocket?.removeEventListener("error", onConnectError)
                    settleResolve()
                } catch (e) {
                    console.error("WebSocket handshake failed:", e)
                    this.websocket?.removeEventListener("error", onConnectError)
                    settleReject(e)
                }
            }

            // Don't hang forever if onopen never fires. This happens when the
            // backend is gone but the OS has not yet returned a connection
            // refusal -- common immediately after a wake-from-sleep.
            window.setTimeout(
                () => settleReject(new Error('WebSocket connect timeout')),
                this.connectTimeoutMs
            )
        })
    }

    // --------------------------------------------------------------------------
    // Liveness: heartbeat + wake detection
    // --------------------------------------------------------------------------

    private startHeartbeat(): void {
        this.stopHeartbeat()
        this.heartbeatTimer = window.setInterval(
            () => this.sendPing(this.heartbeatTimeoutMs),
            this.heartbeatIntervalMs
        )
    }

    private stopHeartbeat(): void {
        if (this.heartbeatTimer !== undefined) {
            clearInterval(this.heartbeatTimer)
            this.heartbeatTimer = undefined
        }
        this.clearPongTimer()
        this.missedPongs = 0
    }

    private clearPongTimer(): void {
        if (this.pongTimer !== undefined) {
            clearTimeout(this.pongTimer)
            this.pongTimer = undefined
        }
    }

    /**
     * Send an application-level ping and arm a deadline for the matching pong.
     */
    private sendPing(timeoutMs: number): void {
        if (!this.websocket || this.websocket.readyState !== WebSocket.OPEN) {
            this.declareDead("socket is not OPEN")
            return
        }

        try {
            this.websocket.send(serialize({type: "__ping__", seq: ++this.heartbeatSeq}))
        } catch (e) {
            this.declareDead(`ping failed to send: ${e}`)
            return
        }

        this.clearPongTimer()
        this.pongTimer = window.setTimeout(
            () => this.missedPong(timeoutMs),
            timeoutMs
        )
    }

    private missedPong(timeoutMs: number): void {
        this.pongTimer = undefined
        this.missedPongs += 1
        const busy = this.comm_mgr.awaitingReply() > 0
        if (busy && this.missedPongs < WebSocketTransport.MISSED_PONGS_WHILE_BUSY) {
            console.debug(`No __pong__ within ${timeoutMs}ms while a request is in flight ` +
                          `(${this.missedPongs} in a row); Python may be busy, pinging again`)
            this.sendPing(this.heartbeatTimeoutMs)
            return
        }
        this.declareDead(`no __pong__ within ${timeoutMs}ms` +
                         (this.missedPongs > 1 ? ` (${this.missedPongs} in a row)` : ''))
    }

    /** Any inbound traffic proves the socket is alive. */
    private notePong(): void {
        this.clearPongTimer()
        this.missedPongs = 0
    }

    /**
     * Treat the connection as gone.
     *
     * Closes the socket on a best-effort basis -- a half-open socket may never
     * produce an onclose event -- and resolves run() directly so that the
     * CommMgr reconnection path advances immediately rather than waiting on a
     * close that is not coming.
     */
    private declareDead(reason: string): void {
        if (!this.connected && !this.initialized) {
            return   // already handled
        }
        console.warn(`WebSocket declared dead (${reason}); triggering reconnection`)

        this.stopHeartbeat()
        this.connected = false
        this.initialized = false

        const ws = this.websocket
        this.websocket = undefined
        if (ws) {
            try {
                ws.onmessage = null
                ws.onclose = null
                ws.onerror = null
                ws.close(4000, "stale connection")
            } catch (e) {
                console.debug("Error closing stale WebSocket:", e)
            }
        }

        this.finishRun()
    }

    private finishRun(): void {
        const resolve = this.runResolve
        this.runResolve = undefined
        if (resolve) {
            resolve()
        }
    }

    /**
     * Probe the connection right now.
     *
     * Called on wake-from-sleep, tab re-focus and network-up, where the socket
     * is very likely stale but still claims to be OPEN. Uses a short deadline
     * so recovery is fast rather than waiting out a full heartbeat cycle.
     */
    private probeConnection = (): void => {
        if (!this.websocket) {
            return
        }
        if (this.websocket.readyState !== WebSocket.OPEN) {
            this.declareDead("socket not OPEN after wake")
            return
        }
        this.sendPing(this.wakeProbeTimeoutMs)
    }

    private onVisibilityChange = (): void => {
        if (document.visibilityState === "visible") {
            this.probeConnection()
        }
    }

    private attachWakeListeners(): void {
        if (this.wakeListenersAttached) {
            return
        }
        this.wakeListenersAttached = true
        window.addEventListener("online", this.probeConnection)
        window.addEventListener("focus", this.probeConnection)
        window.addEventListener("pageshow", this.probeConnection)
        document.addEventListener("visibilitychange", this.onVisibilityChange)

        // Announce a deliberate departure before the socket goes away.
        //
        // This does NOT distinguish a reload from a tab close -- the browser
        // does not know which is happening when these fire, and won't until
        // the next page load. The backend still has to wait out its grace
        // period to find out.
        //
        // What it does buy is a reliable signal that the departure was
        // deliberate. The backend otherwise infers that from close code 1001,
        // which is not guaranteed to arrive: a tab closed over a flaky link
        // can land as 1006 and be misread as a suspend, which means waiting
        // indefinitely instead of shutting down. An explicit goodbye sent
        // ahead of the close frame removes that failure mode.
        //
        // pagehide only (transport review WS-4).  Until 2026-11-23 it was
        // also sent from beforeunload, which can be cancelled ("Leave
        // site?" -> Stay, or a link that turns out to be a download): Python
        // then took a later abrupt drop (sleep, network) for a deliberate
        // close and ended the session after its 3 s grace.  pagehide is not
        // cancellable, and comes after beforeunload, so the goodbye is the
        // last thing a departing page sends.  Python also forgets a goodbye
        // when anything follows it, which covers older pages.
        window.addEventListener("pagehide", this.sendGoodbye)
    }

    private sendGoodbye = (): void => {
        this.pageLeaving = true
        if (!this.websocket || this.websocket.readyState !== WebSocket.OPEN) {
            return
        }
        try {
            // Must be synchronous -- the page is being torn down and there is
            // no opportunity to await anything.
            this.websocket.send(serialize({type: "__goodbye__"}))
        } catch (e) {
            console.debug("Could not send goodbye:", e)
        }
    }

    private detachWakeListeners(): void {
        if (!this.wakeListenersAttached) {
            return
        }
        this.wakeListenersAttached = false
        window.removeEventListener("online", this.probeConnection)
        window.removeEventListener("focus", this.probeConnection)
        window.removeEventListener("pageshow", this.probeConnection)
        document.removeEventListener("visibilitychange", this.onVisibilityChange)
        window.removeEventListener("pagehide", this.sendGoodbye)
    }
    
    /**
     * Perform WebSocket handshake.
     * 
     * Sends initialization message and waits for acknowledgment.
     */
    private async performHandshake(): Promise<void> {
        return new Promise((resolve, reject) => {
            // Get app context for IDs
            const appContext = this.getAppContext()
            let settled = false

            // Set up one-time listener for initialization response
            const initHandler = (event: MessageEvent) => {
                if (typeof event.data === 'string' || event.data instanceof String) {
                    try {
                        const data = deserialize(event.data as string)
                        
                        if (data.type === 'initialized') {
                            console.debug('WebSocket initialized:', data)
                            this.initialized = true
                            
                            // Remove this handler
                            if (this.websocket) {
                                this.websocket.removeEventListener('message', initHandler)
                            }
                            
                            // Show warnings if any
                            if (Array.isArray(data.warnings) && data.warnings.length > 0) {
                                for (const warning of data.warnings) {
                                    console.warn('Backend warning:', warning)
                                }
                            }
                            
                            settled = true
                            resolve()
                        } else if (data.type === '__refused__') {
                            // This page belongs to another session (WS-2):
                            // a newer process has this port.  Stop for good.
                            if (this.websocket) {
                                this.websocket.removeEventListener('message', initHandler)
                            }
                            settled = true
                            this.comm_mgr.onRefused(String(data.reason ?? ''))
                            reject(new Error('WebSocket handshake refused: ' + (data.reason ?? '')))
                        } else if (data.type === 'warning') {
                            console.warn('Backend warning:', data.message)
                            // Don't resolve yet — wait for 'initialized'
                        }
                    } catch (e) {
                        console.error('Error parsing initialization response:', e)
                        if (this.websocket) {
                            this.websocket.removeEventListener('message', initHandler)
                        }
                        settled = true
                        reject(e)
                    }
                }
            }
            
            // Add handler
            if (this.websocket) {
                this.websocket.addEventListener('message', initHandler)
            }
            
            // Send initialization message
            this.send({
                id: 'initialize',
                direction: 'j2p',
                frontend_id: appContext?.frontend_id || this.comm_mgr.pageId,
                backend_id: appContext?.backend_id || null,
                comm_mgr_id: this.comm_mgr.comm_mgr_id,
                claim: this.claim
            })
            
            // Timeout after 5 seconds
            // Remove the listener before rejecting so a late 'initialized'
            // message can't set this.initialized = true on a connection
            // that was already declared failed.
            setTimeout(() => {
                if (!settled) {
                    if (this.websocket) {
                        this.websocket.removeEventListener('message', initHandler)
                    }
                    reject(new Error('WebSocket handshake timeout'))
                }
            }, 5000)
        })
    }

    /**
     * Run the WebSocket event loop.
     * 
     * Listens for messages and calls the callback.
     * Blocks until connection closes.
     */
    async run(): Promise<void> {
        
        return new Promise((resolve, reject) => {
            if (!this.websocket) {
                reject(new Error("WebSocket not initialized"))
                return
            }

            // Held so that declareDead() and close() can end run() even when
            // the socket is half-open and never fires onclose.
            this.runResolve = resolve

            // Set up message handler
            this.websocket.onmessage = (event: MessageEvent) => {
                if (typeof event.data === 'string' || event.data instanceof String) {
                    try {
                        const data = deserialize(event.data as string)
                        this.liveness += 1

                        // Transport-level keepalive reply. Handled here and
                        // never surfaced to the application callback.
                        if (data && data.type === "__pong__") {
                            this.notePong()
                            return
                        }

                        // Another page has the session (WS-2).  The close
                        // that follows (SUPERSEDED_CLOSE_CODE) says the same;
                        // either one is enough.
                        if (data && data.type === "__superseded__") {
                            this.comm_mgr.onSuperseded()
                            return
                        }
                        // Python ended the session; the close that follows
                        // (ENDED_CLOSE_CODE) says the same.
                        if (data && data.type === "__ended__") {
                            this.comm_mgr.onEnded(String(data.reason ?? ''))
                            return
                        }

                        // Any inbound traffic at all proves the socket is alive,
                        // so an outstanding pong deadline can be stood down.
                        this.notePong()

                        if (this.onMessageCallback) {
                            this.onMessageCallback(data)
                        }
                    } catch (e) {
                        console.error("Error processing WebSocket message:", e)
                    }
                }
            }

            // Set up close handler
            this.websocket.onclose = (event: CloseEvent) => {
                console.debug(
                    `WebSocket closed: code=${event.code}, ` +
                    `reason=${event.reason || 'none'}, ` +
                    `clean=${event.wasClean}`
                )
                this.stopHeartbeat()
                this.connected = false
                this.initialized = false
                if (event.code === SUPERSEDED_CLOSE_CODE) {
                    this.comm_mgr.onSuperseded()
                } else if (event.code === REFUSED_CLOSE_CODE) {
                    this.comm_mgr.onRefused(event.reason)
                } else if (event.code === ENDED_CLOSE_CODE ||
                           (event.code === GOING_AWAY && !this.pageLeaving)) {
                    this.comm_mgr.onEnded(event.reason || (event.code === GOING_AWAY ? "server closed" : ""))
                }
                this.finishRun()
            }

            // Set up error handler
            this.websocket.onerror = (event: Event) => {
                console.error("WebSocket error:", event)
                // Don't reject here — let onclose handle it
            }

            this.startHeartbeat()
            this.attachWakeListeners()
        })
    }

    private getAppContext(): any {
        return find.context(this.comm_mgr)
    }

    send(message: any): void {
        if (this.websocket && this.websocket.readyState === WebSocket.OPEN) {
            this.websocket.send(serialize(message))
        } else {
            console.warn("WebSocket not ready, message not sent:", message)
        }
    }
    
    close(): void {
        this.stopHeartbeat()
        this.detachWakeListeners()

        if (this.websocket) {
            this.websocket.close()
            this.websocket = undefined
            this.connected = false
            this.initialized = false
        }

        // Ensure a pending run() promise does not outlive the transport.
        this.finishRun()
    }

    isConnected(): boolean {
        return this.websocket !== undefined &&
               this.websocket.readyState === WebSocket.OPEN &&
               this.initialized
    }
}

// ============================================================================
// Jupyter and Colab Comms Transport
// ============================================================================

/**
 * Jupyter and Colab Comms transport created from Python with `anywidget`.
 */
export class CommsTransport implements TransportBase {
    private comm?: any
    private targetName: string
    private isOpen: boolean = false
    private onMessageCallback?: (msg: any) => void
    private shouldRun: boolean = true
    // Resolves run() (JC-4: was a 100 ms poll).
    private stopRun?: () => void
    
    constructor(private comm_mgr: CommMgr) {
        this.targetName = `comm_${comm_mgr.comm_mgr_id}`
    }

    /**
     * Tell Python this page's CommMgr is ready on its comm.  Python sends its
     * own requests on the comm of the page that last did so, and replies on
     * the comm the request came on (transport review JC-1).
     */
    private sendHandshake(): void {
        this.comm.send({
            type: 'cubevis_message',
            comm_mgr_id: this.comm_mgr.comm_mgr_id,
            data: serialize({
                type: 'comm_opened',
                comm_mgr_id: this.comm_mgr.comm_mgr_id,
                frontend_ready: true
            })
        })
    }
    
    setMessageCallback(callback: (msg: any) => void): void {
        this.onMessageCallback = callback
    }
    
    async connect(): Promise<void> {

        try {
            // Register handlers BEFORE opening the comm so we
            // never miss a fast reply from the Python kernel.
            // We create the comm object first, wire up handlers, then open it.
            this.comm = await this.retrieveComm()

            if (!this.comm) {
                throw new Error("Could not create Jupyter comm")
            }

            // handlers wired before any open/send call
            this.comm.onMsg = (msg: any) => {
                this.handleJupyterMessage(msg)
            }

            this.comm.onClose = (msg: any) => {
                this.handleCommClose(msg)
            }

//          // Now open the comm — this sends the comm_open message to the kernel
//          if (typeof this.comm.open === 'function') {
//              // @jupyter/services IComm (JupyterLab 4) and ipywidgets Comm both
//              // expose open(). Classic Notebook's new_comm() opens implicitly.
//              this.comm.open({
//                  comm_mgr_id: this.comm_mgr.comm_mgr_id,
//                  type: 'initialization',
//                  frontend_ready: true
//              })
//          }

            this.isOpen = true

            // Send explicit handshake so the backend knows we're ready
            this.sendHandshake()

        } catch (e) {
            console.error("Error initializing Comms:", e)
            throw e
        }
    }
    
    async run(): Promise<void> {

        // Keep alive until shutdown
        if (!this.shouldRun || !this.isOpen) return
        await new Promise<void>(resolve => { this.stopRun = resolve })

    }
    
    // --------------------------------------------------------------------------
    // Comm creation — three-path strategy for environment compatibility
    // --------------------------------------------------------------------------

    /**
     * Retrieve a Colab or Jupyter comm object injected with `anywidget` from Python.
     * Colab.
     *
     * Resolution order:
     *   1. See if injected comm is available directly (Jupyter Lab and Colab when
     *      retrieved from within the cell where the injection occurred)
     *   2. Colab open second comm using the same `comm_mgr_id` (Colab when retrieved
     *      from a cell that is not the cell where the injection occurred). Messages
     *      are delivered to all comms opened to the same identifier.
     */
    private async retrieveComm(): Promise<any> {
        const target_id = this.comm_mgr.comm_mgr_id
        // A comm of this CommMgr's own: the bridge's claim() hands its comm
        // to the first CommMgr and a new comm to each later one.  Two copies
        // of the GUI rendered from one bridge render (the cell output and an
        // Output View restored together) shared the comm, and comm.onMsg held
        // only the last copy's handler (2026-12-03).  A bridge without
        // claim() (older) gives its one comm to all, as before.
        const take = (): any => {
            const slot = window["cubevis_" + target_id]
            if (!slot?.comm) return undefined
            return typeof slot.claim === "function" ? slot.claim() : slot.comm
        }
        let cachedComm = take()
        // The bridge sets window["cubevis_"+id] from an ESM imported
        // asynchronously; this model can initialise first.  Wait for it a
        // while before giving up (JC-3) -- until 2026-11-24 it was looked for
        // once, and a lost race read as "No active session -- re-run the cell".
        const colabHere = typeof google !== "undefined" && google?.colab?.kernel?.comms
        for (let waited = 0; !cachedComm && !colabHere && waited < 5000; waited += 100) {
            await new Promise(resolve => setTimeout(resolve, 100))
            cachedComm = take()
        }
        console.debug(`retrieveComm: target_id=${target_id} found=${!!cachedComm}`)

        if ( cachedComm ) {
            console.debug(`CommsTransport.retrieveComm: retrieved comm for ${target_id}`)
            const el = window["cubevis_" + target_id].dbg_el
            if ( el ) {
                el.insertAdjacentHTML( 'beforeend',
                                       `<div style="padding:5px;background:#ccf">` +
                                         `✅ Comm Retrieved (${target_id})</div>` )
            }
            return cachedComm
        }

        const isColab = typeof google !== "undefined" && google?.colab?.kernel?.comms
        if (isColab) {

            // Colab isolates each cell output in its own iframe so window is not shared.
            // BroadcastChannel is same-origin and works across all Colab output iframes.
            //
            // The widget bridge ESM holds the single kernel comm and acts as relay:
            //
            //   JS -> Python:
            //     CommsTransport posts to bc_tx ("cubevis_tx_<id>")
            //     Widget bridge bc_tx.onmessage → channel.send() → Python _recv
            //
            //   Python -> JS:
            //     Python calls self._bridge.send(envelope) → anywidget model →
            //     model.on("msg:custom") in widget ESM → bc_rx.postMessage(envelope)
            //     CommsTransport bc_rx.onmessage → colabComm.onMsg → handleJupyterMessage
            //
            // Kernel comm.send() does NOT deliver to JS channel.messages in Colab
            // (confirmed by diagnostic testing). The anywidget model channel is the
            // only reliable Python->JS path in Colab.

            const bc_tx = new BroadcastChannel(`cubevis_tx_${target_id}`)
            const bc_rx = new BroadcastChannel(`cubevis_rx_${target_id}`)

            const colabComm: any = {
                onMsg:    null as any,
                onClose:  null as any,
                // JS->Python: post to tx bus; widget bridge relays to kernel
                send: (data: any) => { bc_tx.postMessage(data) },
                on_msg:   (cb: Function) => { colabComm.onMsg = cb },
                on_close: (cb: Function) => { colabComm.onClose = cb },
                close:    () => {
                    bc_tx.close()
                    bc_rx.close()
                    delete (window as any)[`cubevis_rx_cb_${target_id}`]
                }
            }

            // Python->JS delivery handler — called by either path:
            const onRx = (msg: any) => {
                //const envelope = (msg && msg.type === "cubevis_reply") ? msg.envelope : msg
                //console.log(`<${++MESSAGE_COUNTER}> CUBEVIS onRx: request_id=${envelope?.request_id} type=${envelope?.type}`)
                if (colabComm.onMsg) {
                    colabComm.onMsg({ content: { data: msg }, buffers: [] })
                    // After each message, check if any deferred messages are now ready
                    // (binary tokens may have arrived since the envelope was deferred)
                    this.checkDeferredMessages()
                }
            }

            // Path 1: same-iframe — widget bridge calls window callback directly
            // (BroadcastChannel does NOT fire in the sender's own context)
            ;(window as any)[`cubevis_rx_cb_${target_id}`] = onRx
            // Called by bridge ESM after storing a binary token,
            // so deferred envelopes waiting for that token can be dispatched
            ;(window as any)[`cubevis_binary_arrived_${target_id}`] = () => {
                this.checkDeferredMessages()
            }

            // Path 2: cross-iframe — widget bridge posts on bc_rx
            bc_rx.onmessage = (event: MessageEvent) => onRx(event.data)

            return colabComm
        }

        return null
    }

    // --------------------------------------------------------------------------
    // Message handling
    // --------------------------------------------------------------------------

    /** Recursively substitute __binary__ tokens with typed arrays from window._cubevis_bin_* */
    private substituteBinary(obj: any): any {
        // Never recurse into typed arrays or ArrayBuffers - pass them through unchanged
        if (obj instanceof Uint8Array || obj instanceof Float32Array ||
            obj instanceof Float64Array || obj instanceof Int32Array ||
            obj instanceof Uint16Array || obj instanceof Int16Array ||
            obj instanceof ArrayBuffer) {
            return obj
        }
        if (obj && typeof obj === 'object' && '__binary__' in obj) {
            const token = obj['__binary__']
            const stored = (window as any)[`_cubevis_bin_${token}`]
            if (stored) {
                delete (window as any)[`_cubevis_bin_${token}`]
                return stored
            }
            console.warn("CUBEVIS: missing binary token:", token)
            return obj
        }
        if (Array.isArray(obj)) return obj.map((v: any) => this.substituteBinary(v))
        if (obj && typeof obj === 'object') {
            // Only recurse into plain objects — leave class instances (Bokeh models,
            // typed arrays, etc.) completely untouched to preserve their prototypes
            // and methods (e.g. .get() on Bokeh models).
            if (ArrayBuffer.isView(obj)) return obj
            if (Object.getPrototypeOf(obj) !== Object.prototype) return obj
            const out: any = {}
            for (const k of Object.keys(obj)) out[k] = this.substituteBinary(obj[k])
            return out
        }
        return obj
    }

    /** Check if all binary tokens for a deferred message have arrived, and if so dispatch it. */
    private checkDeferredMessages(): void {
        const deferred: any[] = (window as any)['_cubevis_deferred_msgs'] || []
        const remaining: any[] = []
        for (const item of deferred) {
            const tokens: string[] = item.tokens
            const allReady = tokens.every(t => (window as any)[`_cubevis_bin_${t}`] !== undefined)
            if (allReady) {
                this.dispatchMessage(item.msg)
            } else {
                remaining.push(item)
            }
        }
        ;(window as any)['_cubevis_deferred_msgs'] = remaining
    }

    private dispatchMessage(msg: any): void {
        try {
            const content = msg.content || {}
            const dataWrapper = content.data || {}
            const serializedData = dataWrapper.data

            let data
            if (serializedData && typeof serializedData === 'string') {
                data = deserialize(serializedData)
            } else if (dataWrapper.type) {
                data = dataWrapper
            } else {
                return
            }

            if (data.type === 'ping' || data.type === 'heartbeat' ||
                data.type === 'comm_opened' || data.type === 'closing') {
                return
            }



            data = this.substituteBinary(data)

            if (this.onMessageCallback) {
                this.onMessageCallback(data)
            }
        } catch (e) {
            console.error("Error dispatching message:", e)
        }
    }

    private handleJupyterMessage(msg: any): void {
        try {
            const content = msg.content || {}
            const dataWrapper = content.data || {}
            const tokens: string[] = dataWrapper.pending_binary_tokens || []

            if (tokens.length > 0) {
                // Some binary arrays not yet arrived - defer until all tokens present
                const allReady = tokens.every(t => (window as any)[`_cubevis_bin_${t}`] !== undefined)
                if (!allReady) {
                    if (!(window as any)['_cubevis_deferred_msgs']) {
                        (window as any)['_cubevis_deferred_msgs'] = []
                    }
                    ;(window as any)['_cubevis_deferred_msgs'].push({ msg, tokens })
                    return
                }
            }

            this.dispatchMessage(msg)

        } catch (e) {
            console.error("Error handling Jupyter comm message:", e)
        }
    }

    private handleCommClose(_msg: any): void {
        console.debug(`Jupyter comm closed for ${this.targetName}`)
        this.isOpen = false
        this.shouldRun = false
        this.stopRun?.()
    }

    // --------------------------------------------------------------------------
    // Public send / close / isConnected
    // --------------------------------------------------------------------------

    send(message: any): void {
        if (!this.comm || !this.isOpen) {
            console.warn("Jupyter Comm not initialized, message not sent:", message)
            return
        }

        try {
            this.comm.send({
                type: 'cubevis_message',
                comm_mgr_id: this.comm_mgr.comm_mgr_id,
                data: serialize(message)
            })
        } catch (e) {
            console.error("Error sending message via Jupyter Comm:", e)
        }
    }

    close(): void {
        this.shouldRun = false
        this.stopRun?.()

        if (this.comm && this.isOpen) {
            try {
                this.comm.send({
                    type: 'cubevis_message',
                    comm_mgr_id: this.comm_mgr.comm_mgr_id,
                    data: serialize({
                        type: 'closing',
                        comm_mgr_id: this.comm_mgr.comm_mgr_id
                    })
                })

                this.comm.close()
                console.debug(`Closed Jupyter comm for ${this.targetName}`)

            } catch (e) {
                console.error("Error closing Jupyter comm:", e)
            } finally {
                this.comm = undefined
                this.isOpen = false
            }
        }
    }

    isConnected(): boolean {
        return this.comm !== undefined && this.isOpen
    }
}
