/** The one message bar for changes the server did not accept. */
import { writable } from 'svelte/store';
import { detailText } from '$lib/api/jobs';

/** What went wrong, or null. The layout shows it until the user dismisses it or a save works. */
export const notice = writable<string | null>(null);

/** Say why a request failed. `error` is what `$lib/api/client` returns: "401: {body}", or an exception. */
export function readableError(error: string): string {
	const [, status, body = ''] = error.match(/^(\d{3}): ([\s\S]*)$/) ?? [];
	if (!status) return 'Could not reach the server. Check your connection, then try again.';
	if (status === '401') return 'Set a valid operator token in Settings (gear icon), then try again.';
	const detail = detailText(body).trim();
	if (Number(status) < 500 && detail) return /[.!?]$/.test(detail) ? detail : `${detail}.`;
	return `Server error (${status}). Try again.`;
}

export function reportFailure(what: string, error: string): void {
	notice.set(`${what} ${readableError(error)}`);
}

export function clearNotice(): void {
	notice.set(null);
}
