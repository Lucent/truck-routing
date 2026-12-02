import { layers, namedFlavor } from "/static/vendor/basemaps.mjs";

// MapLibre style for one theme: the local basemap, with the overlay layers drawn under its labels.
export function style(flavor, sources, overlay) {
	const base = layers("protomaps", namedFlavor(flavor), { lang: "en" });
	const labels = base.findIndex((layer) => layer.type === "symbol");
	return {
		version: 8,
		// Map label fonts come from Protomaps' own host, not from this server. With no internet the
		// request fails and MapLibre draws the labels itself in the browser's sans-serif.
		glyphs: "https://protomaps.github.io/basemaps-assets/fonts/{fontstack}/{range}.pbf",
		sprite: `${location.origin}/static/vendor/sprites/${flavor}`,
		sources: {
			protomaps: { type: "vector", tiles: [`${location.origin}/tiles/{z}/{x}/{y}.mvt`], maxzoom: 15, attribution: "© OpenStreetMap contributors, Protomaps" },
			...sources,
		},
		layers: [...base.slice(0, labels), ...overlay, ...base.slice(labels)],
	};
}
