// Pick route colors that stay apart under deuteranopia, using Ptree's color math.
//
// usage: node scripts/palette.mjs [PTREE_DIR] > app/palette.json
//
// Two sets: "colors" for white paper and the light map, "dark" for the dark map.
// Candidates are OKLCH colors inside sRGB with enough contrast against their ground.
// The score of a set is its worst pair: the smaller of the CIEDE2000 distance in normal
// vision and under deuteranopia. Greedy start, then swaps until no swap raises the floor.
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";

const ptree = process.argv[2] || `${process.env.HOME}/Ptree`;
const m = await import(pathToFileURL(resolve(ptree, "apache/htdocs/colors/math.js")));

const COUNT = 12;

function search(ground) {
	const groundLum = m.lum(ground);
	const cands = [];
	for (let L = 0.30; L <= 0.951; L += 0.05)
		for (let C = 0.0; C <= 0.30; C += 0.03)
			for (let h = 0; h < 360; h += C === 0 ? 360 : 10) {
				const lin = m.oklch2lin(L, C, h);
				if (!m.gamut(lin) || m.contrast(m.lum(lin), groundLum) < 2.2)
					continue;
				cands.push({ L, C, hex: m.hex(lin), n: m.labUnder(lin), d: m.labUnder(lin, m.DEUTANOPIA) });
			}

	const dist = (a, b) => Math.min(m.de00(a.n, b.n), m.de00(a.d, b.d));
	const floor = (set) => Math.min(...set.flatMap((a, i) => set.slice(i + 1).map((b) => dist(a, b))));

	// greedy farthest-point start from the neutral that contrasts most with the ground
	const neutrals = cands.filter((c) => c.C === 0);
	let set = [neutrals.reduce((a, b) => (Math.abs(b.L - groundLum) > Math.abs(a.L - groundLum) ? b : a))];
	while (set.length < COUNT)
		set.push(cands.reduce((best, c) => {
			const d = Math.min(...set.map((s) => dist(s, c)));
			return d > best.d ? { c, d } : best;
		}, { d: -1 }).c);

	// swap any member for any candidate while the worst pair improves
	for (let improved = true; improved;) {
		improved = false;
		for (let i = 0; i < set.length; i++) {
			let base = floor(set);
			for (const c of cands) {
				if (set.includes(c))
					continue;
				const trial = set.with(i, c);
				const f = floor(trial);
				if (f > base + 1e-6) {
					set = trial;
					base = f;
					improved = true;
				}
			}
		}
	}
	return { worst: Number(floor(set).toFixed(1)), colors: set.map((c) => c.hex) };
}

const light = search([1, 1, 1]);
const dark = search([0.015, 0.015, 0.018]);
console.log(JSON.stringify({
	source: "scripts/palette.mjs with Ptree colors/math.js",
	worst_pair_de2000: light.worst,
	colors: light.colors,
	dark_worst_pair_de2000: dark.worst,
	dark: dark.colors,
}, null, 1));
