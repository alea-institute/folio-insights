<script lang="ts">
	import type { TaskTreeNode } from '$lib/api/client';
	import { returnFocus } from '$lib/returnFocus';

	let { kind, task, nodes, onconfirm, ondismiss }: {
		kind: 'merge' | 'move';
		task: TaskTreeNode;
		nodes: TaskTreeNode[];
		onconfirm: (target: TaskTreeNode) => Promise<unknown>;
		ondismiss: () => void;
	} = $props();

	let chosen = $state('');
	let saving = $state(false);

	/** A task can merge into any other. It moves only out of its own branch, to a new parent. */
	let targets = $derived(nodes.filter((n) => n.is_task && n.id !== task.id && (kind === 'merge' ||
		(!n.path.startsWith(`${task.path}.`) && n.path !== task.path.split('.').slice(0, -1).join('.')))));

	let byPath = $derived(new Map(nodes.map((n) => [n.path, n.label])));
	const fullName = (n: TaskTreeNode) => n.path.split('.')
		.map((_, i, steps) => byPath.get(steps.slice(0, i + 1).join('.'))).join(' › ');

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		const target = targets.find((n) => n.id === chosen);
		if (!target || saving) return;
		saving = true;
		await onconfirm(target);
		saving = false;
	}

	/** The browser's own close comes a moment after Escape, and would swallow the next key. */
	function handleKeydown(e: KeyboardEvent) {
		if (e.key !== 'Escape') return;
		e.preventDefault();
		ondismiss();
	}

	/** The browser keeps the keyboard inside a modal dialog. */
	function modal(node: HTMLDialogElement) {
		node.showModal();
	}
</script>

<dialog role="dialog" aria-labelledby="target-title" use:returnFocus use:modal
	onkeydown={handleKeydown} onclose={ondismiss}>
	<form onsubmit={submit}>
		<h2 id="target-title">{kind === 'merge' ? 'Merge' : 'Move'} "{task.label}"</h2>
		{#if targets.length}
			<p>
				{kind === 'merge'
					? 'Its units, subtasks, and contradictions go to the chosen task.'
					: 'It goes under the chosen task, with its subtasks.'}
			</p>
			<label for="target-task">{kind === 'merge' ? 'Merge into' : 'Move under'}</label>
			<!-- svelte-ignore a11y_autofocus -->
			<select id="target-task" bind:value={chosen} autofocus>
				<option value="" disabled>Choose task</option>
				{#each targets as node (node.id)}
					<option value={node.id}>{fullName(node)}</option>
				{/each}
			</select>
		{:else}
			<p>No other task to choose.</p>
		{/if}
		<div class="actions">
			<button type="button" onclick={ondismiss}>Cancel</button>
			{#if targets.length}
				<button type="submit" class="confirm" disabled={!chosen || saving}>
					{kind === 'merge' ? 'Merge Task' : 'Move Task'}
				</button>
			{/if}
		</div>
	</form>
</dialog>

<style>
	dialog {
		margin: auto;
		width: min(440px, 90vw);
		padding: var(--lg);
		color: var(--text);
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		box-shadow: 0 8px 32px rgb(0 0 0 / 40%);
	}

	dialog::backdrop {
		background: rgb(0 0 0 / 50%);
	}

	h2 {
		font-size: 18px;
		font-weight: 600;
		overflow-wrap: anywhere;
	}

	p {
		margin: var(--xs) 0 var(--md);
		font-size: 14px;
		color: var(--text-dim);
	}

	label {
		display: block;
		margin-bottom: var(--xs);
		font-size: 13px;
		color: var(--text-dim);
	}

	select {
		width: 100%;
		min-height: 44px;
		padding: var(--sm);
		font-size: 16px;
		color: var(--text);
		background: var(--surface2);
		border: 1px solid var(--border);
		border-radius: 4px;
	}

	.actions {
		display: flex;
		justify-content: flex-end;
		gap: var(--sm);
		margin-top: var(--md);
	}

	button {
		min-height: 44px;
		padding: 0 var(--md);
		border-radius: 4px;
		font-size: 14px;
		color: var(--text-dim);
	}

	.confirm {
		font-weight: 600;
		color: var(--bg);
		background: var(--accent);
	}

	.confirm:disabled {
		opacity: 0.5;
		cursor: default;
	}
</style>
