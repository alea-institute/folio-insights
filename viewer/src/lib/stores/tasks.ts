/**
 * Svelte stores for task hierarchy state.
 */
import { writable, get } from 'svelte/store';
import {
	fetchTaskTree,
	fetchTaskDetail,
	fetchTaskUnits,
	reviewTask as apiReviewTask,
	bulkApproveTasks,
	fetchContradictions,
	fetchDiscoveryStats,
	submitHierarchyEdit,
	type TaskTreeNode,
	type TaskDetailResponse,
	type TaskUnitGroup,
	type ContradictionResponse,
	type DiscoveryStatsResponse,
} from '$lib/api/client';
import { newestLoad } from '$lib/latest';
import { isSelected, onCorpusChange } from './corpus';
import { clearNotice, reportFailure } from './notice';
import { offerUndo, saved } from './undo';

// ---------------------------------------------------------------------------
// Tree state
// ---------------------------------------------------------------------------

/** Full task tree data loaded from the API. */
export const taskTreeData = writable<TaskTreeNode[]>([]);

/** Currently selected task node ID. */
export const selectedTaskId = writable<string | null>(null);

/** What the reviewer is doing to the selected task: its name or its target is still open. */
export const taskAction = writable<'edit' | 'merge' | 'move' | null>(null);
selectedTaskId.subscribe(() => taskAction.set(null));

/** Tree display mode: tasks only or all FOLIO concepts. */
export const taskTreeMode = writable<'tasks_only' | 'all_concepts'>('tasks_only');

/** Search text for filtering the task tree. */
export const taskSearchText = writable<string>('');

// ---------------------------------------------------------------------------
// Detail state
// ---------------------------------------------------------------------------

/** Detail data for the currently selected task. */
export const taskDetail = writable<TaskDetailResponse | null>(null);

/** Knowledge units grouped by type for the selected task. */
export const taskUnits = writable<TaskUnitGroup[]>([]);

/** Currently selected knowledge unit ID within the detail pane. */
export const selectedUnitId = writable<string | null>(null);

/** Loading state for task detail/units. */
export const taskLoading = writable<boolean>(false);

// ---------------------------------------------------------------------------
// Filter state
// ---------------------------------------------------------------------------

/** Active unit type filters (empty = all types). */
export const unitTypeFilter = writable<string[]>([]);

/** Active confidence band filter. */
export const confidenceBandFilter = writable<string>('all');

/** Active review status filter. */
export const reviewStatusFilter = writable<string>('all');

/** Active flag filters (contradictions, orphans, jurisdiction). */
export const flagFilter = writable<string[]>([]);

// ---------------------------------------------------------------------------
// Contradictions
// ---------------------------------------------------------------------------

/** Contradictions for the current corpus. */
export const contradictions = writable<ContradictionResponse[]>([]);

/** Currently selected contradiction ID. */
export const selectedContradictionId = writable<string | null>(null);

// ---------------------------------------------------------------------------
// Stats
// ---------------------------------------------------------------------------

/** Discovery statistics for the current corpus. */
export const discoveryStats = writable<DiscoveryStatsResponse | null>(null);

// ---------------------------------------------------------------------------
// Announcement (aria-live)
// ---------------------------------------------------------------------------

/** Status announcement for screen readers. */
export const taskAnnouncement = writable<string>('');

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

const treeLoad = newestLoad();
const detailLoad = newestLoad();
const unitsLoad = newestLoad();
const contradictionsLoad = newestLoad();
const statsLoad = newestLoad();

onCorpusChange(() => {
	for (const begin of [treeLoad, detailLoad, unitsLoad, contradictionsLoad, statsLoad]) begin();
	taskTreeData.set([]);
	selectedTaskId.set(null);
	taskDetail.set(null);
	taskUnits.set([]);
	selectedUnitId.set(null);
	taskLoading.set(false);
	contradictions.set([]);
	selectedContradictionId.set(null);
	discoveryStats.set(null);
});

/**
 * Load the task tree for a corpus.
 */
export async function loadTaskTree(corpusId: string, mode?: string): Promise<void> {
	const isNewest = treeLoad();
	const result = await fetchTaskTree(corpusId, mode);
	if (!isNewest()) return;
	if (!('error' in result)) {
		taskTreeData.set(result);
		// Auto-select first task node if none selected
		const currentId = get(selectedTaskId);
		if (!currentId && result.length > 0) {
			const firstTask = findFirstTask(result);
			if (firstTask) {
				selectedTaskId.set(firstTask.id);
			}
		}
	} else {
		taskTreeData.set([]);
		reportFailure('Tasks not loaded.', result.error);
	}
}

/**
 * Find the first task node (is_task: true) in a flat list of tree nodes.
 */
function findFirstTask(nodes: TaskTreeNode[]): TaskTreeNode | null {
	for (const node of nodes) {
		if (node.is_task) return node;
	}
	return null;
}

/**
 * Load detail for a specific task.
 */
export async function loadTaskDetail(corpusId: string, taskId: string): Promise<void> {
	const isNewest = detailLoad();
	taskLoading.set(true);
	const result = await fetchTaskDetail(corpusId, taskId);
	if (!isNewest()) return;
	if (!('error' in result)) {
		taskDetail.set(result);
	} else {
		taskDetail.set(null);
	}
	taskLoading.set(false);
}

/**
 * Load knowledge units for a specific task.
 */
export async function loadTaskUnits(corpusId: string, taskId: string): Promise<void> {
	const isNewest = unitsLoad();
	const result = await fetchTaskUnits(corpusId, taskId);
	if (!isNewest()) return;
	if (!('error' in result)) {
		taskUnits.set(result);
		// Auto-select first unit
		if (result.length > 0 && result[0].units.length > 0) {
			selectedUnitId.set(result[0].units[0].id);
		} else {
			selectedUnitId.set(null);
		}
	} else {
		taskUnits.set([]);
		selectedUnitId.set(null);
		reportFailure('Units not loaded.', result.error);
	}
}

/**
 * Submit a task review decision.
 */
export async function submitTaskReview(
	corpusId: string,
	taskId: string,
	status: string,
	editedLabel?: string,
	note?: string
): Promise<boolean> {
	const result = await saved(apiReviewTask(corpusId, taskId, status, editedLabel, note));
	if ('error' in result) {
		reportFailure('Decision not saved.', result.error);
		return false;
	}
	clearNotice();
	taskAnnouncement.set(`Task ${status}`);
	offerUndo(corpusId, result.undo_id, `Task ${status}`, () => reloadTasks(corpusId, taskId));
	// The reviewer may have moved on while the decision was saved.
	if (!isSelected(corpusId)) return true;
	if (get(selectedTaskId) === taskId) taskDetail.set(result);
	// Reload tree and totals to reflect review status change
	const mode = get(taskTreeMode) === 'tasks_only' ? 'tasks_only' : undefined;
	await Promise.all([loadTaskTree(corpusId, mode), loadDiscoveryStats(corpusId)]);
	return true;
}

/** Merge a task into another, or move it under another, and show the task that remains. */
export async function putTask(
	corpusId: string, kind: 'merge' | 'move', task: TaskTreeNode, target: TaskTreeNode
): Promise<boolean> {
	const merge = kind === 'merge';
	const result = await saved(submitHierarchyEdit(corpusId, kind, task.id, target.id));
	const failed = 'error' in result;
	if (failed) {
		reportFailure(merge ? 'Task not merged.' : 'Task not moved.', result.error);
	} else {
		clearNotice();
		const what = `"${task.label}" ${merge ? 'merged into' : 'moved under'} "${target.label}"`;
		taskAnnouncement.set(what);
		offerUndo(corpusId, result.undo_id, what, () => reloadTasks(corpusId, task.id));
	}
	// After a failure too: a drag has already moved the task on the screen.
	if (isSelected(corpusId)) await reloadTasks(corpusId, merge && !failed ? target.id : task.id);
	return !failed;
}

/** Load everything the tasks page shows again. `taskId` gets the selection; if it is gone, the
 *  first task does. */
export async function reloadTasks(corpusId: string, taskId = get(selectedTaskId)): Promise<void> {
	const mode = get(taskTreeMode) === 'tasks_only' ? 'tasks_only' : undefined;
	await loadTaskTree(corpusId, mode);
	if (!isSelected(corpusId)) return;
	const tree = get(taskTreeData);
	const shown = tree.find((n) => n.id === taskId) ?? findFirstTask(tree);
	selectedTaskId.set(shown?.id ?? null);
	if (!shown) taskDetail.set(null);
	await Promise.all([
		loadContradictions(corpusId),
		loadDiscoveryStats(corpusId),
		...(shown ? [loadTaskDetail(corpusId, shown.id), loadTaskUnits(corpusId, shown.id)] : []),
	]);
}

/**
 * Load contradictions for a corpus.
 */
export async function loadContradictions(corpusId: string): Promise<void> {
	const isNewest = contradictionsLoad();
	const result = await fetchContradictions(corpusId);
	if (!isNewest()) return;
	if (!('error' in result)) {
		contradictions.set(result);
	} else {
		contradictions.set([]);
	}
}

/**
 * Load discovery statistics for a corpus.
 */
export async function loadDiscoveryStats(corpusId: string): Promise<void> {
	const isNewest = statsLoad();
	const result = await fetchDiscoveryStats(corpusId);
	if (!isNewest()) return;
	if (!('error' in result)) {
		discoveryStats.set(result);
	} else {
		discoveryStats.set(null);
	}
}
