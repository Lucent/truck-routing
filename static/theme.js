{
	// the checkbox is the theme state; this runs right after it in the page, so it is restored before anything paints
	const dark = document.getElementById("dark");
	const saved = localStorage.getItem("Theme");
	dark.checked = saved === "Dark" || (matchMedia("(prefers-color-scheme: dark)").matches && saved !== "Light");
	dark.addEventListener("change", () => localStorage.setItem("Theme", dark.checked ? "Dark" : "Light"));
}
