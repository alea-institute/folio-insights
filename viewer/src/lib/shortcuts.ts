/** True while a field has the keyboard, so a key press is text. */
export function isTyping(e: KeyboardEvent): boolean {
	return ['INPUT', 'TEXTAREA', 'SELECT'].includes((e.target as HTMLElement | null)?.tagName ?? '');
}

/**
 * True when a key press is not a page shortcut: it belongs to the browser or system (Ctrl+R
 * reloads, it does not reject), or a dialog covers what the shortcut would act on.
 */
export function isClaimed(e: KeyboardEvent): boolean {
	return e.ctrlKey || e.metaKey || e.altKey ||
		document.querySelector('[role="dialog"], [role="alertdialog"]') !== null;
}
