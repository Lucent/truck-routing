{
	// the bar is the state: it advances a second at a time between the page's own reloads
	const bar = document.getElementById("solving");
	const left = bar.labels[0].nextElementSibling;
	const tick = () => {
		const seconds = Math.max(0, bar.max - bar.value);
		left.value = seconds ? `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")} left.` : "Finishing.";
		if (bar.value >= bar.max + 3) location.reload();
		bar.value += 1;
	};
	tick();
	setInterval(tick, 1000);
}
