import * as maplibregl from "/static/vendor/maplibre-gl.mjs";
import { style } from "/static/base.js";

const id = (id) => document.getElementById(id);

const figure = id("spot");
const dark = id("dark");
const pair = id("pair");
const marks = [...figure.querySelectorAll("[data-lon]")];

const lnglat = (mark) => [Number(mark.dataset.lon), Number(mark.dataset.lat)];
const shown = () => marks.filter((mark) => !mark.hidden);

// On the checklist the checked row picks whose marks show; a page with no rows shows them all.
function choose() {
	const checked = document.querySelector("[name=check]:checked");
	marks.forEach((mark) => mark.hidden = checked && mark.dataset.stop !== checked.value);
}

// Both spots in view with room around them. Zoom 15 is the closest framing: about half a mile across,
// enough to show the cross streets and their names, and the deepest level the tiles hold.
const frame = () => shown().reduce((bounds, mark) => bounds.extend(lnglat(mark)), new maplibregl.LngLatBounds());
const fit = { padding: 90, maxZoom: 15 };

// A dashed line joins the spots being compared, so the gap reads at any zoom.
function gap() {
	const line = { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: shown().map(lnglat) } };
	return { type: "FeatureCollection", features: shown().length > 1 ? [line] : [] };
}

function look() {
	return style(dark.checked ? "dark" : "light", { gap: { type: "geojson", data: gap() } }, [
		{ id: "gap", type: "line", source: "gap", paint: { "line-color": dark.checked ? "white" : "black", "line-width": 2, "line-dasharray": [2, 2] } },
	]);
}

choose();
const map = new maplibregl.Map({ container: "spot-canvas", style: look(), bounds: frame(), fitBoundsOptions: fit });
map.addControl(new maplibregl.NavigationControl({ showCompass: false }));

// Marks are positioned with left/top, like the route map's pins.
function place() {
	shown().forEach((mark) => {
		const point = map.project(lnglat(mark));
		mark.style.left = `${point.x}px`;
		mark.style.top = `${point.y}px`;
	});
}

function check() {
	choose();
	map.getSource("gap").setData(gap());
	map.fitBounds(frame(), { ...fit, animate: false });
	place();
}

// Where a location can be typed in, clicking the map fills it.
function pick(event) {
	pair.value = `${event.lngLat.lat.toFixed(6)}, ${event.lngLat.lng.toFixed(6)}`;
}

map.on("move", place);
map.on("resize", place);
if (pair)
	map.on("click", pick);
document.querySelectorAll("[name=check]").forEach((radio) => radio.addEventListener("change", check));
dark.addEventListener("change", () => map.setStyle(look()));
place();
