import { readFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

const key = (await readFile(join(homedir(), 'Library/Application Support/AgriVision Pro/pages-origin.key'), 'utf8')).trim();
if (!/^[\w-]{64}$/.test(key)) throw Error('Invalid origin key');
const result = await fetch('https://agrivision-pro.pages.dev/_station/check', {
  headers: {'X-AgriVision-Origin-Key':key},
  redirect:'error', signal: AbortSignal.timeout(18000)
});
const status = await result.json().catch(() => ({}));
for (const name of ['vision','telemetry']) console.log(name, status[name] === true ? 'ready' : 'unavailable');
if (!result.ok || !status.vision || !status.telemetry) process.exitCode = 1;
