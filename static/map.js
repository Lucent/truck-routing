import * as maplibregl from "/static/vendor/maplibre-gl.mjs";
import { style } from "/static/base.js";

const id = (id) => document.getElementById(id);

const figure = id("map");
const dark = id("dark");
const pins = [...figure.querySelectorAll("[data-lon]")];
const [west, south, east, north] = figure.dataset.bounds.split(",").map(Number);

// Basemap and routes for the current theme.
function look() {
	const flavor = dark.checked ? "dark" : "light";
	const line = { type: "line", source: "routes", layout: { "line-join": "round", "line-cap": "round" } };
	return style(flavor, { routes: { type: "geojson", data: JSON.parse(id("routes").textContent) } }, [
		{ ...line, id: "casing", paint: { "line-color": dark.checked ? "black" : "white", "line-width": 7 } },
		{ ...line, id: "routes", paint: { "line-color": ["get", flavor], "line-width": 4 } },
	]);
}

const map = new maplibregl.Map({ container: "canvas", style: look(), bounds: [west, south, east, north] });
map.addControl(new maplibregl.NavigationControl({ showCompass: false }));

// Pins are real links positioned with left/top rather than transforms, so their hint popovers anchor to them.
function place() {
	pins.forEach((pin) => {
		const point = map.project([pin.dataset.lon, pin.dataset.lat]);
		pin.style.left = `${point.x}px`;
		pin.style.top = `${point.y}px`;
	});
}

// Pointing at a truck's row or pin fades the other routes; CSS fades the other pins.
function single_out(event) {
	const truck = event.target.closest("[data-truck]")?.dataset.truck;
	map.setPaintProperty("routes", "line-opacity", truck ? ["case", ["==", ["get", "truck"], Number(truck)], 1, 0.12] : 1);
}

map.on("move", place);
map.on("resize", place);
map.once("load", () => document.addEventListener("pointerover", single_out));
dark.addEventListener("change", () => map.setStyle(look()));
place();
