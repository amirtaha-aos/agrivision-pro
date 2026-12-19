import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import LiveCropView, { unpackMessage } from './LiveCropView';
import { TextDecoder, TextEncoder } from 'util';

test('shows a matching annotated frame and independent session count, and stops its socket', async () => {
  const originalSocket = global.WebSocket;
  const originalFetch = global.fetch;
  const originalAudio = window.AudioContext;
  const play = jest.fn();
  window.AudioContext = class {
    state = 'running';
    currentTime = 0;
    resume = jest.fn().mockResolvedValue();
    close = jest.fn().mockResolvedValue();
    createOscillator = () => ({
      frequency: {}, connect: jest.fn(), start: play, stop: jest.fn(),
    });
    createGain = () => ({
      gain: { setValueAtTime: jest.fn(), linearRampToValueAtTime: jest.fn() },
      connect: jest.fn(),
    });
  };
  const sockets = [];
  global.WebSocket = class {
    static OPEN = 1;
    readyState = 1;
    send = jest.fn();
    close = jest.fn();
    constructor() { sockets.push(this); }
  };
  global.fetch = jest.fn().mockResolvedValue({ok:true, json:async()=>({samples:[{
    id:'apple-canada-okanagan', title:'Orchard', crop:'apple', available:true, poster_url:'/poster',
  }]})});
  try {
    render(<LiveCropView language="en" />);
    await screen.findByRole('option',{name:'Orchard'});
    fireEvent.change(screen.getByLabelText('Apple model'), {target:{value:'orchard'}});
    fireEvent.change(screen.getByLabelText('Apple detection'), {target:{value:'detail'}});
    fireEvent.click(screen.getByRole('button',{name:'Start inspection'}));
    await waitFor(()=>expect(sockets).toHaveLength(1));
    const socket = sockets[0];
    act(()=>{socket.onopen();socket.onmessage({data:JSON.stringify({type:'ready'})});});
    expect(JSON.parse(socket.send.mock.calls[0][0])).toMatchObject({detector:'orchard', detail:true});
    expect(socket.send).toHaveBeenCalledWith('next');
    act(()=>socket.onmessage({data:JSON.stringify({
      type:'frame', mode:'apple', detector:'orchard', image:'AAAA', seconds:1, visible:1, reference_visible:3, reference_unique:5, total:7, width:100, height:80,
      reference_boxes:[{id:1051,box:[.17,.2,.35,.4]}],
      objects:[{id:12,box:[.2,.2,.4,.4],confirmed:true,confidence:.6,appearance:'inspect_surface'}],
    })}));
    expect(screen.getByRole('button',{name:'#12 Check surface spot'})).toBeVisible();
    expect(screen.getByText(/experimental fruit count/)).toBeVisible();
    expect(screen.getByText(/Reference · labelled fruit/)).toHaveTextContent('3');
    expect(screen.getByText(/Reference · unique fruit/)).toHaveTextContent('5');
    fireEvent.click(screen.getByLabelText('Show reference boxes'));
    expect(document.querySelector('span.border-fuchsia-300')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Show reference boxes'));
    expect(document.querySelector('span.border-fuchsia-300')).not.toBeInTheDocument();
    expect(screen.getByText('Tracks counted').parentElement).toHaveTextContent('7');
    expect(screen.getByText('Apples in frame').parentElement).toHaveTextContent('1');

    const sendQuality = issues => act(() => socket.onmessage({ data: JSON.stringify({
      type: 'frame', mode: 'apple', image: 'AAAA', seconds: 2, visible: issues.length ? null : 0, total: 7,
      analysis_skipped: issues.length > 0,
      objects: [], quality: { issues, light_support_pct: 100 },
    }) }));
    const sendDarkFrame = () => sendQuality(['blur_or_low_texture', 'underexposed']);
    const audioButton = screen.getByRole('button', { name: /Alarm sound/ });
    expect(audioButton).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(audioButton);
    await waitFor(() => expect(audioButton).toHaveAttribute('aria-pressed', 'true'));
    sendDarkFrame();
    expect(screen.getByText('Frame analysis skipped due to capture quality.')).toBeVisible();
    expect(screen.getByText('Tracks counted').parentElement).toHaveTextContent('7');
    expect(screen.queryByText(/No identifiable apples/)).not.toBeInTheDocument();
    sendDarkFrame();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    sendDarkFrame();
    expect(screen.getByRole('alert')).toHaveTextContent('Image too dark');
    sendDarkFrame();
    expect(play).toHaveBeenCalledTimes(1);
    for (let i = 0; i < 4; i++) sendQuality([]);
    expect(screen.getByRole('alert')).toBeVisible();
    sendQuality([]);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText('Frame analysis skipped due to capture quality.')).not.toBeInTheDocument();
    sendQuality(['clipped_highlights']);
    sendQuality(['blur_or_low_texture']);
    sendDarkFrame();
    expect(screen.getByRole('alert')).toHaveTextContent('Image too dark');
    sendQuality(['clipped_highlights']);
    expect(screen.getByRole('alert')).toHaveTextContent('Highlights are blown out');
    expect(play).toHaveBeenCalledTimes(2);

    fireEvent.click(screen.getByRole('button',{name:'Stop'}));
    expect(socket.close).toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('Stopped');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Inspection target'), {target:{value:'plant'}});
    fireEvent.click(screen.getByRole('button',{name:'Start inspection'}));
    await waitFor(()=>expect(sockets).toHaveLength(2));
    act(()=>sockets[1].onopen());
    expect(JSON.parse(sockets[1].send.mock.calls[0][0]).view).toBe('plant');
    act(()=>sockets[1].onmessage({data:JSON.stringify({
      type:'frame',mode:'tree_crowns',image:'AAAA',seconds:0,visible:1,total:0,width:100,height:80,
      objects:[{id:1,box:[.1,.2,.4,.6],appearance:'inspect_yellow',yellow_percent:24}],
    })}));
    expect(screen.getByText('Candidate tree crowns').parentElement).toHaveTextContent('1');
    expect(screen.getByText(/Yellow share of measured foliage/)).toHaveTextContent('24%');
  } finally {
    global.WebSocket = originalSocket;
    global.fetch = originalFetch;
    window.AudioContext = originalAudio;
  }
});

test('a late sample catalog cannot start playback after the user selects a local video', async () => {
  const originalFetch = global.fetch;
  const originalSocket = global.WebSocket;
  const previousUrl = window.location.href;
  let loadCatalog;
  global.fetch = jest.fn(() => new Promise(resolve => { loadCatalog = resolve; }));
  global.WebSocket = jest.fn();
  window.history.replaceState({}, '', '?view=live&sample=apple-canada-okanagan');
  try {
    render(<LiveCropView language="en" />);
    fireEvent.change(screen.getByLabelText('Video source'), { target: { value: 'file' } });
    expect(screen.getByLabelText('Select video')).toBeVisible();
    await act(async () => loadCatalog({
      ok: true,
      json: async () => ({ samples: [{ id: 'apple-canada-okanagan', title: 'Orchard', crop: 'apple', available: true }] }),
    }));
    expect(screen.getByRole('button', { name: 'Start inspection' })).toBeDisabled();
    expect(global.WebSocket).not.toHaveBeenCalled();
  } finally {
    global.WebSocket = originalSocket;
    global.fetch = originalFetch;
    window.history.replaceState({}, '', previousUrl);
  }
});

test('one binary frame keeps the JPEG paired with its own metadata', () => {
  const previous = global.TextDecoder;
  global.TextDecoder = TextDecoder;
  try {
    const header = new TextEncoder().encode(JSON.stringify({type:'frame', visible:12, seconds:4.5}));
    const bytes = new Uint8Array(4 + header.length + 4);
    new DataView(bytes.buffer).setUint32(0, header.length);
    bytes.set(header, 4);
    bytes.set([255, 216, 255, 217], 4 + header.length);
    const data = unpackMessage(bytes.buffer);
    expect(data.image.type).toBe('image/jpeg');
    expect(data.image.size).toBe(4);
    expect(data.visible).toBe(12);
    expect(data.seconds).toBe(4.5);
    expect(() => unpackMessage(bytes.buffer.slice(0, 7))).toThrow('Incomplete');
    bytes[0] = 127;
    expect(() => unpackMessage(bytes.buffer)).toThrow('Invalid');
  } finally { global.TextDecoder = previous; }
});

test('automatically selects the installed orchard model and negotiates JPEG transport', async () => {
  const originalFetch = global.fetch, originalSocket = global.WebSocket;
  const samples = [{id:'apple-canada-okanagan', title:'Orchard', crop:'apple', available:true, poster_url:'/poster'}];
  global.fetch = jest.fn().mockResolvedValue({ok:true, json:async () => ({samples, installed_detectors:{'orchard-v2':true}})});
  const socket = { close:jest.fn(), send:jest.fn() };
  global.WebSocket = jest.fn(() => socket);
  try {
    const view = render(<LiveCropView />);
    await screen.findByRole('option', {name:'Orchard'});
    expect(screen.getByLabelText('Apple model')).toHaveValue('orchard-v2');
    fireEvent.click(screen.getByRole('button', {name:'Start inspection'}));
    act(() => socket.onopen());
    expect(JSON.parse(socket.send.mock.calls[0][0])).toMatchObject({detector:'orchard-v2', transport:'jpeg-v1'});
    act(() => socket.onclose());
    expect(screen.getByRole('alert')).toHaveTextContent('Live connection ended');
    view.unmount();
  } finally { global.fetch = originalFetch; global.WebSocket = originalSocket; }
});

test('missing soybean weights never silently switch a plot count to foliage analysis', async () => {
  const originalFetch = global.fetch, originalSocket = global.WebSocket;
  const previous = window.location.href;
  window.history.replaceState(null, '', '?view=live&sample=soybean-seedling-plot');
  const samples = [{id:'soybean-seedling-plot', title:'Plot', crop:'soybean', available:true}];
  global.fetch = jest.fn().mockResolvedValue({ok:true, json:async () => ({samples, installed_detectors:{'soy-seedlings':false}})});
  global.WebSocket = jest.fn();
  try {
    render(<LiveCropView />);
    expect(await screen.findByRole('alert')).toHaveTextContent('--install-models');
    expect(screen.getByRole('button', {name:'Start inspection'})).toBeDisabled();
    expect(global.WebSocket).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Soybean model'), {target:{value:'legacy'}});
    expect(screen.getByRole('button', {name:'Start inspection'})).toBeEnabled();
  } finally {
    global.fetch = originalFetch;
    global.WebSocket = originalSocket;
    window.history.replaceState(null, '', previous);
  }
});
