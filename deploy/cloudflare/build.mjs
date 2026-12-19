import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { mkdir, writeFile } from 'node:fs/promises';
await mkdir(new URL('./pages/', import.meta.url), { recursive: true });
await build({ entryPoints: [fileURLToPath(new URL('./worker.js', import.meta.url))], outfile: fileURLToPath(new URL('./pages/_worker.js', import.meta.url)),
  bundle: true, format: 'esm', platform: 'browser', target: 'es2022', minify: true });
await writeFile(new URL('./pages/_routes.json', import.meta.url), JSON.stringify({ version: 1, include: ['/*'], exclude: [] }));
await writeFile(new URL('./pages/index.html', import.meta.url), '<!doctype html><title>AgriVision Pro</title>');
