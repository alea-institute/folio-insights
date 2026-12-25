/** Svelte action for a dialog: when it closes, focus goes back to where it was. */
export function returnFocus(_dialog: HTMLElement) {
	const opener = document.activeElement as HTMLElement | null;
	return {
		destroy() {
			if (opener?.isConnected) opener.focus();
		},
	};
}
