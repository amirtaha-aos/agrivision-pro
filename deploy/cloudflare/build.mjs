import { build } from 'esbuild';
import { mkdir, writeFile } from 'node:fs/promises';
await mkdir(new URL('./pages/', import.meta.url), { recursive: true });
await build({ entryPoints: [new URL('./worker.js', import.meta.url).pathname], outfile: new URL('./pages/_worker.js', import.meta.url).pathname,
  bundle: true, format: 'esm', platform: 'browser', target: 'es2022', minify: true });
await writeFile(new URL('./pages/_routes.json', import.meta.url), JSON.stringify({ version: 1, include: ['/*'], exclude: [] }));
await writeFile(new URL('./pages/index.html', import.meta.url), '<!doctype html><title>AgriVision Pro</title>');
