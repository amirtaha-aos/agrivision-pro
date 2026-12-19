import http from 'node:http';
import fs from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import WebSocket from 'ws';
import { route } from './routes.js';

// Fixed endpoints only. No listener on the LAN, no key in a URL or command line.
const key = fs.readFileSync(join(homedir(),'Library/Application Support/AgriVision Pro/pages-origin.key'),'utf8').trim();
if (!/^[\w-]{64}$/.test(key)) throw Error('Invalid origin key');
const endpoint = 'wss://agrivision-pro.pages.dev/_station/connect';
const replyHeaders = ['content-type','content-range','accept-ranges','content-disposition','x-capture-timestamp','x-processing-mode'];
let delay = 1000;
let client;
let stopping = false;
function connect() {
  const active = new Map();
  const link = new WebSocket(endpoint, {headers:{'X-AgriVision-Origin-Key':key},
    perMessageDeflate:false, followRedirects:false, handshakeTimeout:20000, maxPayload:4*1024*1024});
  client = link;
  let alive = true;
  let heartbeat;
  function send(value) {
    if (link.readyState === WebSocket.OPEN) link.send(Buffer.isBuffer(value) ? value : JSON.stringify(value));
  }
  function stop(id, type='end') {
    const item = active.get(id);
    if (!item) return;
    active.delete(id);
    if (type) send({id,type});
    item.abort();
  }
  function start(meta) {
    const {id,path,method='GET',type} = meta;
    const dest = route(path, method, type === 'ws');
    if (!dest || active.size>=48 || active.has(id)) return send({id,type:'error'});
    const {port} = dest;
    if (type === 'ws') {
      const ws=new WebSocket('ws://127.0.0.1:'+port+dest.path, {origin:'http://127.0.0.1:'+port,
        handshakeTimeout:7000, perMessageDeflate:false, maxPayload:8*1024*1024});
      const pending=[];
      active.set(id, {abort:()=>ws.terminate(),write:data=>{
        if (ws.readyState === 1) ws.send(data);
        else if (pending.length<5) pending.push(data);
        else stop(id,'error');
      }});
      ws.on('open',()=>{ for (const msg of pending) ws.send(msg); pending.length=0; });
      ws.on('message',(msg,binary)=>{
        if (link.bufferedAmount>16*1024*1024) return stop(id,'error');
        send(binary ? Buffer.concat([Buffer.from(id),msg]) : {id,type:'text',value:msg.toString()});
      });
      ws.on('close',()=>stop(id));
      ws.on('error',()=>stop(id,'error'));
      return;
    }
    const headers={};
    for (const name of ['accept','range','content-type']) {
      if (meta.headers?.[name]) headers[name]=meta.headers[name];
    }
    const req=http.request({hostname:'127.0.0.1',port,path:dest.path,method,headers,timeout:85000},res=>{
      const headers={};
      for (const name of replyHeaders) if (res.headers[name]) headers[name]=res.headers[name];
      send({id,type:'headers',status:res.statusCode,headers});
      res.on('data',data=>{
        if (link.readyState!==1) return stop(id,null);
        res.pause();
        link.send(Buffer.concat([Buffer.from(id),data]),err=>err ? stop(id,'error') : res.resume());
      });
      res.on('error',()=>stop(id,'error'));
      res.on('end',()=>stop(id));
    });
    req.on('timeout',()=>stop(id,'error'));
    req.on('error',()=>stop(id,'error'));
    active.set(id, {abort:()=>req.destroy(),write:data=>req.write(data),end:()=>req.end()});
  }
  link.on('open',()=>{
    delay=1000;
    console.log('AgriVision station connected.');
    heartbeat=setInterval(()=>{
      if (!alive) return link.terminate();
      alive=false;
      link.send('ping');
    },25000);
  });
  link.on('message',(raw,binary)=>{
    alive=true;
    if (binary) {
      const id = raw.subarray(0,36).toString();
      active.get(id)?.write(raw.subarray(36));
      return;
    }
    if (raw.toString()==='pong') return;
    let meta;
    try {
      meta=JSON.parse(raw);
      const {id,type}=meta;
      if (!/^[a-f0-9-]{36}$/.test(id)) return;
      if (type==='request'||type==='ws') start(meta);
      if (type==='text') active.get(id)?.write(meta.value);
      if (type==='end') active.get(id)?.end?.();
      if (type==='cancel') stop(id,null);
    } catch { if (meta?.id) stop(meta.id,'error'); }
  });
  link.on('error',e=>console.warn('Station handshake or transport error:',e.code||e.message.slice(0,70)));
  link.on('close',()=>{
    clearInterval(heartbeat);
    for (const id of active.keys()) stop(id,null);
    if (!stopping) {
      console.log('Station disconnected. Retrying in',delay/1000,'seconds.');
      setTimeout(connect,delay);
      delay=Math.min(delay*2,30000);
    }
  });
}
for (const name of ['SIGINT','SIGTERM']) process.on(name,()=>{stopping=true;client?.terminate();process.exit(0);});
connect();
