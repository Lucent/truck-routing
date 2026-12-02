// The floor plan's staging squares. A square's place is its transform; dragging one, or clicking the plan while a single truck is drawn, moves it. The server answers with every line as it now runs, and each is set in place for the stylesheet to morph (site.css transitions d).
const figure = document.getElementById("floor");
const svg = figure.querySelector("svg");
let held;
let grip;

// A pointer position in the plan's own units.
function point(event) {
	return new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
}

function move(spot, x, y) {
	spot.setAttribute("transform", `translate(${x.toFixed(1)} ${y.toFixed(1)})`);
}

async function put(spot) {
	const { e, f } = spot.transform.baseVal[0].matrix;
	figure.ariaBusy = "true";
	const reply = await fetch("/staging", { method: "POST", body: new URLSearchParams({ truck: spot.dataset.truck, x: e, y: f }) });
	const { lines, feet } = await reply.json();
	svg.querySelectorAll(".line").forEach((line) => line.firstElementChild.setAttribute("d", lines[line.dataset.truck]));
	document.querySelectorAll("td[data-code]").forEach((cell) => cell.textContent = `${feet[cell.dataset.code]} ft`);
	figure.ariaBusy = "false";
}

// The square keeps the place under the pointer where it was taken hold of.
function grab(event) {
	held = event.target.closest(".spot");
	if (!held)
		return;
	const at = point(event);
	const { e, f } = held.transform.baseVal[0].matrix;
	grip = { x: at.x - e, y: at.y - f };
	held.setPointerCapture(event.pointerId);
}

function drag(event) {
	if (!held)
		return;
	const at = point(event);
	move(held, at.x - grip.x, at.y - grip.y);
}

// Letting go of a square places it. A click on the plan itself places the one square drawn, if only one is.
function drop(event) {
	if (held) {
		put(held);
		held = null;
		return;
	}
	const drawn = [...svg.querySelectorAll(".spot")].filter((spot) => spot.checkVisibility());
	if (drawn.length !== 1)
		return;
	const at = point(event);
	move(drawn[0], at.x, at.y);
	put(drawn[0]);
}

svg.addEventListener("pointerdown", grab);
svg.addEventListener("pointermove", drag);
svg.addEventListener("pointerup", drop);
