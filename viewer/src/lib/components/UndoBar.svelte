<script lang="ts">
	import { done, undoLast, undone } from '$lib/stores/undo';
	import { isTyping } from '$lib/shortcuts';

	let last = $derived($done.at(-1));

	function handleKeydown(e: KeyboardEvent) {
		if (e.key.toLowerCase() !== 'z' || e.shiftKey || e.altKey || isTyping(e)) return;
		if (document.querySelector('[role="dialog"], [role="alertdialog"]')) return;
		e.preventDefault();
		undoLast();
	}

	async function press() {
		await undoLast();
		// The pressed button leaves with the last decision; keep the keyboard on the page.
		if (!$done.length) document.getElementById('main-content')?.focus();
	}
</script>

<svelte:window onkeydown={handleKeydown} />

<div class="sr-only" aria-live="polite">{$undone}</div>
{#if last}
	<div class="undo-bar" role="group" aria-label="Last decision">
		<span>{last.what}</span>
		<button onclick={press} title="Undo (Z)">Undo</button>
	</div>
{/if}

<style>
	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}

	.undo-bar {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--md);
		padding: 0 var(--md);
		background: var(--surface2);
		border-top: 1px solid var(--border);
		font-size: 14px;
		flex-shrink: 0;
	}

	span {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	button {
		flex-shrink: 0;
		min-height: 44px;
		padding: 0 var(--md);
		color: var(--accent);
		font-weight: 600;
	}
</style>
