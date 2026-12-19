import { DurableObject } from 'cloudflare:workers';
import { route } from './routes.js';

// No public hostname, secrets or persistent field data on this Worker.
// Only the authenticated Pages gateway has a binding to the relay.
export default { fetch() { return new Response(null, {status:404}); } };
const send = (target, packet) => target.send(JSON.stringify(packet));
const offline = () => Response.json({detail:'The field station is offline.'}, { status:503 });
const idLength = 36;
const enc = new TextEncoder();
const dec = new TextDecoder();
function packet(id, bytes) {
  const frame = new Uint8Array(idLength + bytes.byteLength);
  frame.set(enc.encode(id));
  frame.set(new Uint8Array(bytes), idLength);
  return frame;
}
function close(ws) {
  try { ws.close(1000, 'Channel closed'); } catch {}
}
export class FieldStation extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.pending = new Map();
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair('ping', 'pong'));
  }
  station() { return this.ctx.getWebSockets('station').find(ws => ws.readyState === 1); }
  async fetch(req) {
    const url = new URL(req.url);
    const path = url.pathname + url.search;
    const upgrade = req.headers.get('Upgrade')?.toLowerCase() === 'websocket';
    if (path === '/_station/connect' && upgrade) {
      for (const existing of this.ctx.getWebSockets('station')) close(existing);
      this.drop();
      const [client, server] = Object.values(new WebSocketPair());
      server.serializeAttachment({station:true});
      this.ctx.acceptWebSocket(server, ['station']);
      return new Response(null, {status:101, webSocket:client});
    }
    const host = this.station();
    if (path === '/_station/health') return Response.json({connected:!!host});
    if (!host) return offline();
    if (!route(path, req.method, upgrade)) return new Response(null,{status:403});
    if (this.pending.size >= 24 || this.ctx.getWebSockets('viewer').length >= 24) {
      return new Response('Station busy', { status:429 });
    }
    const id = crypto.randomUUID();
    if (upgrade) {
      const [client, server] = Object.values(new WebSocketPair());
      server.serializeAttachment({id, expires:Number(req.headers.get('X-Session-Expires'))});
      this.ctx.acceptWebSocket(server, ['viewer',id]);
      send(host,{id,type:'ws',path});
      return new Response(null, {status:101,webSocket:client});
    }
    const headers = {};
    for (const name of ['content-type','range','accept']) {
      if (req.headers.has(name)) headers[name] = req.headers.get(name);
    }
    const length = Number(req.headers.get('content-length'));
    if (length > 100*1024*1024) return new Response('Upload exceeds 100 MiB',{status:413});
    const {readable,writable} = new TransformStream();
    const writer = writable.getWriter();
    let resolve;
    const response = new Promise(done => { resolve = done; });
    const timer = setTimeout(() => this.finish(id, true), 90000);
    this.pending.set(id,{writer,readable,resolve,timer,head:req.method==='HEAD'});
    writer.closed.catch(() => this.finish(id, true));
    try {
      send(host,{type:'request',id,path,method:req.method,headers});
      if (req.body) {
        let total=0;
        for await (const chunk of req.body) {
          total+=chunk.length;
          if (!this.pending.has(id)) break;
          if (total > 100*1024*1024) {
            this.finish(id,true);
            return new Response('Upload exceeds 100 MiB',{status:413});
          }
          for (let i=0;i<chunk.length;i+=262144) host.send(packet(id,chunk.subarray(i,i+262144)));
        }
      }
      send(host,{id,type:'end'});
      return await response;
    } catch { this.finish(id,true); return offline(); }
  }
  finish(id, abort=false) {
    const p = this.pending.get(id);
    if (!p) return;
    this.pending.delete(id);
    clearTimeout(p.timer);
    p.resolve(offline());
    if (abort) {
      p.writer.abort().catch(()=>{});
      try { if (this.station()) send(this.station(),{id,type:'cancel'}); } catch {}
    } else p.writer.close().catch(()=>{});
  }
  drop() {
    for (const id of this.pending.keys()) this.finish(id,true);
    for (const socket of this.ctx.getWebSockets('viewer')) close(socket);
  }
  async webSocketMessage(ws, message) {
    const info=ws.deserializeAttachment();
    if (!info.station) {
      const host=this.station();
      if (!host || !(info.expires > Date.now())) return close(ws);
      if (typeof message === 'string') send(host,{id:info.id,type:'text',value:message});
      else host.send(packet(info.id,message));
      return;
    }
    if (ws!==this.station()) return;
    const binary=typeof message!=='string';
    const meta=binary ? {} : JSON.parse(message);
    const id=binary ? dec.decode(message.slice(0,idLength)) : meta.id;
    if (!id) return;
    const p=this.pending.get(id);
    if (p) {
      if (binary) {
        try { await p.writer.write(new Uint8Array(message,idLength)); }
        catch { this.finish(id,true); }
      } else if (meta.type==='headers') {
        clearTimeout(p.timer);
        const body = p.head || [204,205,304].includes(meta.status) ? null : p.readable;
        p.resolve(new Response(body,{status:meta.status,headers:meta.headers}));
      } else if (meta.type==='end' || meta.type==='error') this.finish(id,meta.type==='error');
      return;
    }
    const viewer=this.ctx.getWebSockets(id)[0];
    if (!viewer) return;
    if (!(viewer.deserializeAttachment().expires > Date.now())) return close(viewer);
    if (binary) viewer.send(message.slice(idLength));
    else if (meta.type==='text') viewer.send(meta.value);
    else close(viewer);
  }
  webSocketClose(ws) {
    const info=ws.deserializeAttachment();
    close(ws);
    const host=this.station();
    if (info.station) {
      if (!host || host === ws) this.drop();
    } else if (host) send(host,{id:info.id,type:'cancel'});
  }
  webSocketError(ws) { this.webSocketClose(ws); }
}
