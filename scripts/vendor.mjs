// Copies the browser's share of node_modules into static/vendor/ and downloads the Protomaps
// sprites, which are not on npm. Runs after every `npm install` (./install.sh).
import { copyFile, mkdir, writeFile } from "node:fs/promises";

const root = new URL("../", import.meta.url).pathname;
const out = `${root}static/vendor/`;
await mkdir(`${out}sprites`, { recursive: true });

const files = {
	"maplibre-gl/dist/maplibre-gl.mjs": "maplibre-gl.mjs",
	"maplibre-gl/dist/maplibre-gl-worker.mjs": "maplibre-gl-worker.mjs",
	"maplibre-gl/dist/maplibre-gl.css": "maplibre-gl.css",
	"@protomaps/basemaps/dist/esm/index.js": "basemaps.mjs",
};
for (const [from, to] of Object.entries(files)) await copyFile(`${root}node_modules/${from}`, out + to);

// The sprite set basemaps.mjs is drawn for: bump v4 when @protomaps/basemaps moves to a new one.
const sprites = "https://protomaps.github.io/basemaps-assets/sprites/v4/";
for (const flavor of ["light", "dark"])
	for (const name of [flavor, `${flavor}@2x`])
		for (const kind of [".json", ".png"]) {
			const response = await fetch(sprites + name + kind);
			if (!response.ok) throw new Error(`${sprites}${name}${kind}: ${response.status}`);
			await writeFile(`${out}sprites/${name}${kind}`, Buffer.from(await response.arrayBuffer()));
		}
