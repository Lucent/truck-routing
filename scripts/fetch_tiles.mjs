// Download vector map tiles for the delivery area from the public Protomaps build
// into data/tiles/{z}/{x}/{y}.mvt.gz, so the web map works with no internet.
//
// usage: node scripts/fetch_tiles.mjs [BUILD]      BUILD like 20261129, from https://maps.protomaps.com/builds
// needs: ./install.sh (pmtiles comes from package.json)
//
// Only tile coordinates are requested; nothing about the deliveries is sent.
import { existsSync } from "node:fs";
import { mkdir, writeFile } from "node:fs/promises";
import { gzipSync } from "node:zlib";
import { PMTiles } from "../node_modules/pmtiles/dist/esm/index.js";

const build = process.argv[2] || "20261129";
// everywhere the address data reaches and a little past it: Etowah and Athens to Greeneville, Jellico to the Smokies
const [west, south, east, north] = [-85.0, 35.15, -82.9, 36.65];
const MAXZOOM = 15;
const root = new URL("../data/tiles/", import.meta.url).pathname;

const col = (lon, z) => Math.floor((lon + 180) / 360 * 2 ** z);
const row = (lat, z) => Math.floor((1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * 2 ** z);

const wanted = [];
for (let z = 0; z <= MAXZOOM; z++)
	for (let x = col(west, z); x <= col(east, z); x++)
		for (let y = row(north, z); y <= row(south, z); y++)
			if (!existsSync(`${root}${z}/${x}/${y}.mvt.gz`))	// a rerun only fetches what is missing
				wanted.push([z, x, y]);

const archive = new PMTiles(`https://build.protomaps.com/${build}.pmtiles`);
let saved = 0, bytes = 0, next = 0;

async function worker() {
	while (next < wanted.length) {
		const [z, x, y] = wanted[next++];
		const tile = await archive.getZxy(z, x, y);
		if (!tile)
			continue;
		const packed = gzipSync(Buffer.from(tile.data));
		await mkdir(`${root}${z}/${x}`, { recursive: true });
		await writeFile(`${root}${z}/${x}/${y}.mvt.gz`, packed);
		saved++;
		bytes += packed.length;
		if (saved % 2000 === 0)
			console.log(`${saved} of ${wanted.length}`);
	}
}

await Promise.all(Array.from({ length: 12 }, worker));
console.log(`${saved} tiles, ${(bytes / 1e6).toFixed(0)} MB, zoom 0-${MAXZOOM}, build ${build}`);
