import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { cp, mkdir, writeFile, readFile, rm } from 'node:fs/promises';
const site=new URL('../../dashboard/build/',import.meta.url);
const manifest=JSON.parse(await readFile(new URL('asset-manifest.json',site),'utf8'));
const main=await readFile(new URL(manifest.files['main.js'].replace(/^\//,''),site),'utf8');
if (!main.includes('/auth/me') || !main.includes('/mavlink-api') || !main.includes('/image-api')) {
  throw Error('Build dashboard with REACT_APP_SAME_ORIGIN=1 first.');
}
// Recreate the generated directory so old assets cannot ship in later builds.
const output = new URL('./pages/', import.meta.url);
await rm(output, {recursive:true, force:true});
await mkdir(output, {recursive:true});
await build({ entryPoints: [fileURLToPath(new URL('./worker.js', import.meta.url))], outfile: fileURLToPath(new URL('_worker.js', output)),
  bundle: true, format: 'esm', platform: 'browser', target: 'es2022', minify: true });
await writeFile(new URL('_routes.json', output), JSON.stringify({ version: 1, include: ['/*'], exclude: [] }));
await cp(site,output,{recursive:true,
  filter: path => !/\.map$|\/(?:\.[^/]+|_worker\.js|_routes\.json|_headers|_redirects)$/.test(path)});
