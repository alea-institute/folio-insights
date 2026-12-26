/**
 * Svelte stores for review workflow state.
 */
import { tick } from 'svelte';
import { writable, get } from 'svelte/store';
import {
	fetchTree,
	fetchUnits,
	bulkApprove,
	reviewUnit as apiReviewUnit,
	fetchStats,
	type KnowledgeUnitResponse,
	type ReviewStats,
} from '$lib/api/client';
import { newestLoad } from '$lib/latest';
import { isSelected, onCorpusChange } from './corpus';
import { clearNotice, reportFailure } from './notice';
import { offerUndo, saved } from './undo';
import { confidenceFilter, selectedConcept, treeData } from './tree';

/** Knowledge units for the currently selected concept. */
export const units = writable<KnowledgeUnitResponse[]>([]);

/** Currently focused / selected unit in the detail pane. */
export const selectedUnit = writable<KnowledgeUnitResponse | null>(null);

/** Aggregate review statistics. */
export const reviewStats = writable<ReviewStats | null>(null);

/** Inline editor open flag. */
export const editorOpen = writable<boolean>(false);

/** Unsaved editor text, by `draftKey`. It outlives the editor, which closes on a new selection. */
export const drafts = writable<Record<string, string>>({});
export const draftKey = (corpus: string, unitId: string) => `${corpus}/${unitId}`;

export function dropDraft(key: string): void {
	drafts.update(({ [key]: _dropped, ...rest }) => rest);
}

/** Loading state. */
export const loading = writable<boolean>(false);

/** Status announcement for aria-live region. */
export const announcement = writable<string>('');

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

const treeLoad = newestLoad();
const unitsLoad = newestLoad();
const statsLoad = newestLoad();

onCorpusChange(() => {
	treeLoad();
	unitsLoad();
	statsLoad();
	treeData.set([]);
	selectedConcept.set(null);
	units.set([]);
	selectedUnit.set(null);
	reviewStats.set(null);
	editorOpen.set(false);
	loading.set(false);
});

/** Load a corpus's concept tree. False when it failed or a newer load replaced it. */
export async function loadTree(corpus: string): Promise<boolean> {
	const isNewest = treeLoad();
	const result = await fetchTree(corpus);
	if (!isNewest()) return false;
	if ('error' in result) reportFailure('Concepts not loaded.', result.error);
	treeData.set('error' in result ? [] : result);
	return !('error' in result);
}

/**
 * Load knowledge units for a concept and confidence filter, updating stores.
 */
export async function loadUnits(
	corpus: string,
	conceptIri?: string,
	confidence?: string
): Promise<void> {
	const isNewest = unitsLoad();
	loading.set(true);
	// The list leaves the screen now, so no key may decide a unit of it.
	selectedUnit.set(null);
	const result = await fetchUnits(corpus, conceptIri, confidence);
	if (!isNewest()) return;
	if ('error' in result) {
		units.set([]);
		reportFailure('Units not loaded.', result.error);
	} else {
		units.set(result);
		selectedUnit.set(result[0] ?? null); // Auto-select first unit
	}
	loading.set(false);
}

/**
 * Submit a review decision and update the local store optimistically.
 * False when it was not saved: the unit goes back to what it was and the page says why.
 */
export async function submitReview(
	unitId: string,
	status: string,
	corpus: string,
	editedText?: string,
	note?: string
): Promise<boolean> {
	const before = get(units).find((u) => u.id === unitId);
	// Optimistic update
	units.update((list) =>
		list.map((u) =>
			u.id === unitId
				? { ...u, review_status: status, edited_text: editedText ?? u.edited_text }
				: u
		)
	);

	const result = await saved(apiReviewUnit(unitId, status, corpus, editedText, note));
	if ('error' in result) {
		if (before && isSelected(corpus)) units.update((list) => list.map((u) => (u.id === unitId ? before : u)));
		reportFailure(status === 'edited' ? 'Edit not saved.' : 'Decision not saved.', result.error);
		return false;
	}
	// Update with server response
	if (isSelected(corpus)) {
		units.update((list) => list.map((u) => (u.id === unitId ? result : u)));
		selectedUnit.update((su) => (su?.id === unitId ? result : su));
	}
	clearNotice();

	// Announce for screen readers
	announcement.set(`Unit ${status}`);
	offerUndo(corpus, result.undo_id, `Unit ${status}`, () => reloadUnits(corpus, unitId));

	// Refresh stats
	if (isSelected(corpus)) await refreshStats(corpus);
	return true;
}

export const unitsApproved = (count: number) => `${count} unit${count === 1 ? '' : 's'} approved`;

/** Approve every high-confidence unit nobody has decided on, then show the result. */
export async function approveAllHigh(corpus: string): Promise<void> {
	const result = await saved(bulkApprove(corpus, undefined, 0.8));
	if ('error' in result) {
		reportFailure('Units not approved.', result.error);
		return;
	}
	clearNotice();
	announcement.set(unitsApproved(result.approved_count));
	offerUndo(corpus, result.undo_id, unitsApproved(result.approved_count), () => reloadUnits(corpus));
	if (isSelected(corpus)) await reloadUnits(corpus);
}

/** Load the shown units and the totals again. `unitId`, if shown, gets the selection. */
async function reloadUnits(corpus: string, unitId?: string): Promise<void> {
	await refreshStats(corpus);
	const concept = get(selectedConcept);
	if (concept) {
		const band = get(confidenceFilter);
		await loadUnits(corpus, concept.iri, band === 'all' ? undefined : band);
		const unit = get(units).find((u) => u.id === unitId);
		if (unit) selectedUnit.set(unit);
	}
}

/**
 * Refresh review statistics from the API.
 */
export async function refreshStats(corpus: string): Promise<void> {
	const isNewest = statsLoad();
	const result = await fetchStats(corpus);
	if (isNewest() && !('error' in result)) {
		reviewStats.set(result);
	}
}

/**
 * Navigate to the next or previous unit in the list.
 */
export function navigateUnit(direction: 'next' | 'prev'): void {
	const list = get(units);
	const current = get(selectedUnit);
	if (!current || list.length === 0) return;

	const idx = list.findIndex((u) => u.id === current.id);
	if (idx === -1) return;

	const newIdx = direction === 'next' ? Math.min(idx + 1, list.length - 1) : Math.max(idx - 1, 0);
	selectedUnit.set(list[newIdx]);
	void tick().then(() =>
		document.querySelector('.unit-card.selected')?.scrollIntoView({ block: 'nearest' }));
}
