<script lang="ts">
	import { submitTaskReview, taskAction } from '$lib/stores/tasks';

	let { taskId, label, corpus }: { taskId: string; label: string; corpus: string } = $props();

	// Opened by the button or by E; another task closes it.
	let editing = $derived($taskAction === 'edit');
	let draft = $state('');
	let saving = $state(false);

	const close = () => ($taskAction = null);

	async function save(e: SubmitEvent) {
		e.preventDefault();
		if (!draft.trim() || saving) return;
		saving = true;
		const sent = taskId;
		if (await submitTaskReview(corpus, sent, 'edited', draft.trim()) && sent === taskId) close();
		saving = false;
	}

	function startEdit(node: HTMLInputElement) {
		draft = node.value = label;
		node.focus();
		node.select();
	}
</script>

{#if editing}
	<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
	<form class="controls" aria-label="Edit task name" onsubmit={save}
		onkeydown={(e) => { if (e.key === 'Escape') close(); }}>
		<input aria-label="Task name" bind:value={draft} use:startEdit />
		<button type="submit" class="btn-approve" disabled={!draft.trim() || saving}>Save Edit</button>
		<button type="button" onclick={close}>Discard Edit</button>
	</form>
{:else}
	<div class="controls" role="toolbar" aria-label="Task actions">
		<button class="btn-approve" title="Approve (A)"
			onclick={() => submitTaskReview(corpus, taskId, 'approved')}>Approve</button>
		<button class="btn-reject" title="Reject (R)"
			onclick={() => submitTaskReview(corpus, taskId, 'rejected')}>Reject</button>
		<button class="btn-edit" title="Edit name (E)" onclick={() => ($taskAction = 'edit')}>Edit</button>
		<button title="Merge into another task (G)" onclick={() => ($taskAction = 'merge')}>Merge</button>
		<button title="Move under another task (M)" onclick={() => ($taskAction = 'move')}>Move</button>
	</div>
{/if}

<style>
	.controls {
		display: flex;
		flex-wrap: wrap;
		gap: var(--xs);
		margin-top: var(--sm);
	}

	button {
		min-height: 36px;
		padding: 0 var(--sm);
		border: 1px solid var(--border);
		border-radius: 4px;
		font-size: 13px;
		font-weight: 600;
		color: var(--text);
	}

	button:hover {
		opacity: 0.85;
	}

	button:disabled {
		opacity: 0.5;
		cursor: default;
	}

	.btn-approve {
		background: var(--green);
		border-color: var(--green);
		color: var(--bg);
	}

	.btn-reject {
		border-color: var(--red);
		color: var(--red);
	}

	.btn-edit {
		border-color: var(--accent);
		color: var(--accent);
	}

	input {
		flex: 1 1 200px;
		min-width: 0;
		padding: var(--xs) var(--sm);
		font-size: 16px;
		color: var(--text);
		background: var(--surface2);
		border: 2px solid var(--accent);
		border-radius: 4px;
	}

	@media (max-width: 700px) {
		button {
			min-height: 44px;
		}
	}
</style>
