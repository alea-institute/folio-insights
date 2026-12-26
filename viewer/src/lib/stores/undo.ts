/** The decisions made on this page that can still be undone, newest last. */
import { get, writable } from 'svelte/store';
import { undoDecision } from '$lib/api/client';
import { isSelected, onCorpusChange } from './corpus';
import { clearNotice, reportFailure } from './notice';

interface Done {
	corpus: string;
	id: number;
	/** What was done, as the reader sees it: "Unit approved". */
	what: string;
	/** Show the corpus as it is after the undo. */
	reload: () => Promise<unknown>;
}

export const done = writable<Done[]>([]);

/** What was just undone, for the aria-live region. */
export const undone = writable('');

onCorpusChange(() => {
	done.set([]);
	undone.set('');
});

const saving = new Set<Promise<unknown>>();
let queue: Promise<void> = Promise.resolve();

/** Pass every decision's request through here, so that an undo waits for one still on its way. */
export function saved<T>(request: Promise<T>): Promise<T> {
	saving.add(request);
	void request.finally(() => saving.delete(request));
	return request;
}

/** Offer to undo a decision the server saved. Without an ID it changed nothing. */
export function offerUndo(
	corpus: string, id: number | null | undefined, what: string, reload: Done['reload']
): void {
	undone.set('');
	if (!id || !isSelected(corpus)) return;
	done.update((list) => [...list, { corpus, id, what, reload }].sort((a, b) => a.id - b.id));
}

/** Undo one more decision, after the undos already asked for. */
export function undoLast(): Promise<void> {
	return (queue = queue.then(undoOne));
}

async function undoOne(): Promise<void> {
	while (saving.size) await Promise.allSettled([...saving]);
	const last = get(done).at(-1);
	if (!last) return;
	const result = await undoDecision(last.corpus, last.id);
	const failed = 'error' in result;
	// It can never be undone: something changed since, or the server no longer knows it.
	const gone = failed && /^(404|409)/.test(result.error);
	if (!failed || gone) done.update((list) => list.filter((d) => d !== last));
	if (failed) {
		reportFailure(`Not undone: ${last.what}.`, result.error);
	} else {
		clearNotice();
		undone.set(`Undone: ${last.what}`);
	}
	if ((!failed || gone) && isSelected(last.corpus)) await last.reload();
}
