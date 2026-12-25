<script lang="ts">
	import { get } from 'svelte/store';
	import { draftKey, drafts, dropDraft, editorOpen, selectedUnit, submitReview } from '$lib/stores/review';

	let { unitId, initialText, corpus }: { unitId: string; initialText: string; corpus: string } = $props();

	let key = $derived(draftKey(corpus, unitId));
	let text = $derived($drafts[key] ?? initialText);
	let charCount = $derived(text.length);

	function handleInput(e: Event) {
		const value = (e.currentTarget as HTMLTextAreaElement).value;
		if (value === initialText) dropDraft(key);
		else $drafts[key] = value;
	}

	async function save() {
		const sent = { key, unitId, text };
		if (!(await submitReview(unitId, 'edited', corpus, text))) return; // the draft stays
		// The reviewer may have typed more, or opened another unit, while this was saved.
		if ((get(drafts)[sent.key] ?? sent.text) !== sent.text) return;
		dropDraft(sent.key);
		if (get(selectedUnit)?.id === sent.unitId) editorOpen.set(false);
	}

	function discard() {
		dropDraft(key);
		$editorOpen = false;
	}

	/** The reviewer asked to edit, so typing goes here at once. */
	function focusOnOpen(node: HTMLTextAreaElement) {
		node.focus();
	}

	function handleKeydown(e: KeyboardEvent) {
		if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
			e.preventDefault();
			save();
		} else if (e.key === 'Escape') {
			e.preventDefault();
			discard();
		}
	}
</script>

{#if $editorOpen}
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div class="editor" role="group" aria-label="Inline editor" onkeydown={handleKeydown}>
		<textarea
			value={text}
			oninput={handleInput}
			use:focusOnOpen
			class="editor-textarea"
			aria-label="Edit knowledge unit text"
			rows="4"
		></textarea>
		<div class="editor-footer">
			<span class="char-count">{charCount} chars</span>
			<div class="editor-actions">
				<button class="btn-discard" onclick={discard}>Discard Edit</button>
				<button class="btn-save" onclick={save}>Save Edit</button>
			</div>
		</div>
	</div>
{/if}

<style>
	.editor {
		margin-top: var(--sm);
		animation: expandIn 150ms ease-out;
	}

	@keyframes expandIn {
		from { max-height: 0; opacity: 0; }
		to { max-height: 400px; opacity: 1; }
	}

	.editor-textarea {
		width: 100%;
		padding: var(--sm);
		font-size: 14px;
		line-height: 1.5;
		background: var(--surface2);
		border: 2px solid var(--accent);
		border-radius: 4px;
		color: var(--text);
		resize: vertical;
		min-height: 80px;
	}

	.editor-footer {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-top: var(--xs);
	}

	.char-count {
		font-size: 11px;
		color: var(--text-dim);
	}

	.editor-actions {
		display: flex;
		gap: var(--sm);
	}

	.btn-discard {
		font-size: 13px;
		color: var(--text-dim);
		padding: var(--xs) var(--sm);
	}

	.btn-save {
		font-size: 13px;
		font-weight: 600;
		padding: var(--xs) var(--sm);
		background: var(--accent);
		color: #fff;
		border-radius: 4px;
	}
</style>
