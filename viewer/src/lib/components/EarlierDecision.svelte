<script lang="ts">
	import type { EarlierDecision } from '$lib/api/client';

	let { earlier }: { earlier: EarlierDecision } = $props();

	const labels: Record<string, string> = { approved: 'Approved', rejected: 'Rejected', edited: 'Edited' };
	let day = $derived(earlier.reviewed_at
		? new Date(earlier.reviewed_at).toLocaleDateString(undefined, { dateStyle: 'medium' })
		: '');
</script>

<div class="earlier" role="note" aria-label="Earlier decision">
	<p class="head">
		Source text changed. Earlier decision:
		<strong class={earlier.status}>{labels[earlier.status] ?? earlier.status}</strong>{day && `, ${day}`}
	</p>
	<dl>
		{#if earlier.text}<div><dt>Earlier text</dt><dd>{earlier.text}</dd></div>{/if}
		{#if earlier.edited_text}<div><dt>Reviewer's edit</dt><dd>{earlier.edited_text}</dd></div>{/if}
		{#if earlier.note}<div><dt>Note</dt><dd>{earlier.note}</dd></div>{/if}
	</dl>
</div>

<style>
	.earlier {
		margin-bottom: var(--sm);
		padding: var(--xs) var(--sm);
		border-left: 3px solid var(--orange);
		background: var(--diff-changed);
		font-size: 13px;
		line-height: 1.5;
		overflow-wrap: anywhere;
	}

	.head {
		font-size: 12px;
	}

	.approved {
		color: var(--green);
	}

	.rejected {
		color: var(--red);
	}

	.edited {
		color: var(--accent);
	}

	dt {
		font-size: 11px;
		color: var(--text-dim);
	}

	dd {
		margin: 0 0 var(--xs);
	}
</style>
