/**
 * WebRTC calls signalled over the application's own WebSocket.
 *
 * No public STUN/TURN servers are configured by default: on an intranet the
 * deployment supplies its own coturn instance through VITE_ICE_SERVERS.
 */

export type CallState = "idle" | "calling" | "ringing" | "connected" | "closed" | "failed";

export interface IceServerConfig {
  urls: string | string[];
  username?: string;
  credential?: string;
}

export interface CallSignal {
  kind: "offer" | "answer" | "candidate" | "hangup";
  sdp?: RTCSessionDescriptionInit;
  candidate?: RTCIceCandidateInit;
}

function iceServers(): RTCIceServer[] {
  const raw = import.meta.env.VITE_ICE_SERVERS;
  if (!raw) return [];
  try {
    return JSON.parse(raw) as RTCIceServer[];
  } catch {
    return [];
  }
}

export class CallSession {
  private pc: RTCPeerConnection | null = null;
  private localStream: MediaStream | null = null;
  private readonly send: (signal: CallSignal) => void;
  private readonly onState: (state: CallState) => void;
  private readonly onRemote: (stream: MediaStream) => void;

  constructor(
    send: (signal: CallSignal) => void,
    onState: (state: CallState) => void,
    onRemote: (stream: MediaStream) => void,
  ) {
    this.send = send;
    this.onState = onState;
    this.onRemote = onRemote;
  }

  private ensurePeer(): RTCPeerConnection {
    if (this.pc) return this.pc;
    const pc = new RTCPeerConnection({ iceServers: iceServers() });
    pc.onicecandidate = (event) => {
      if (event.candidate) this.send({ kind: "candidate", candidate: event.candidate.toJSON() });
    };
    pc.ontrack = (event) => {
      const [stream] = event.streams;
      if (stream) this.onRemote(stream);
    };
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "connected") this.onState("connected");
      if (pc.connectionState === "failed") this.onState("failed");
      if (pc.connectionState === "closed") this.onState("closed");
    };
    this.pc = pc;
    return pc;
  }

  async start(video: boolean): Promise<MediaStream> {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true, video });
    this.localStream = stream;
    const pc = this.ensurePeer();
    for (const track of stream.getTracks()) pc.addTrack(track, stream);
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    this.send({ kind: "offer", sdp: offer });
    this.onState("calling");
    return stream;
  }

  async handle(signal: CallSignal): Promise<void> {
    const pc = this.ensurePeer();
    if (signal.kind === "offer" && signal.sdp) {
      await pc.setRemoteDescription(signal.sdp);
      const answer = await pc.createAnswer();
      await pc.setLocalDescription(answer);
      this.send({ kind: "answer", sdp: answer });
      this.onState("ringing");
    } else if (signal.kind === "answer" && signal.sdp) {
      await pc.setRemoteDescription(signal.sdp);
      this.onState("connected");
    } else if (signal.kind === "candidate" && signal.candidate) {
      await pc.addIceCandidate(signal.candidate);
    } else if (signal.kind === "hangup") {
      this.close();
    }
  }

  close(): void {
    this.send({ kind: "hangup" });
    this.localStream?.getTracks().forEach((track) => track.stop());
    this.localStream = null;
    this.pc?.close();
    this.pc = null;
    this.onState("closed");
  }
}
