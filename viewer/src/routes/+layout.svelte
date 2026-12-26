<script lang="ts">
	import '../app.css';
	import { page } from '$app/stores';
	import { confidenceFilter } from '$lib/stores/tree';
	import { reviewStats, refreshStats } from '$lib/stores/review';
	import { corpora, selectedCorpus, loadCorpora } from '$lib/stores/corpus';
	import { clearNotice, notice } from '$lib/stores/notice';
	import NavTabs from '$lib/components/NavTabs.svelte';
	import UndoBar from '$lib/components/UndoBar.svelte';
	import OperatorTokenSettings from '$lib/components/OperatorTokenSettings.svelte';

	import { onMount } from 'svelte';

	let { children } = $props();

	let activePage = $derived<'upload' | 'tasks' | 'review'>(
		$page.url.pathname.startsWith('/upload')
			? 'upload'
			: $page.url.pathname.startsWith('/tasks')
				? 'tasks'
				: 'review'
	);

	onMount(() => {
		loadCorpora();
		refreshStats($selectedCorpus?.id ?? 'default');
	});

	// When selectedCorpus changes, refresh stats
	$effect(() => {
		const sc = $selectedCorpus;
		if (sc) {
			refreshStats(sc.id);
		}
	});

	function setFilter(band: 'all' | 'high' | 'medium' | 'low') {
		$confidenceFilter = band;
	}

	function handleCorpusChange(e: Event) {
		const select = e.target as HTMLSelectElement;
		const corpusId = select.value;
		const corpus = $corpora.find((c) => c.id === corpusId);
		if (corpus) {
			$selectedCorpus = corpus;
		}
	}
</script>

<a class="skip-link" href="#main-content">Skip to content</a>
<div class="app-shell">
	<header class="header">
		<div class="header-left">
			<h1 class="app-title">FOLIO <span class="accent">Insights</span></h1>
			<div class="corpus-selector">
				<select
					value={$selectedCorpus?.id ?? ''}
					onchange={handleCorpusChange}
					aria-label="Corpus selector"
				>
					{#if $corpora.length === 0}
						<option value="">No corpora</option>
					{/if}
					{#each $corpora as corpus}
						<option value={corpus.id}>{corpus.name}</option>
					{/each}
				</select>
			</div>
			<NavTabs {activePage} />
		</div>
		{#if activePage === 'review'}
			<div class="header-center">
				<div class="confidence-tabs" role="group" aria-label="Confidence filter">
					<button
						class="tab"
						class:active={$confidenceFilter === 'all'}
						aria-pressed={$confidenceFilter === 'all'}
						onclick={() => setFilter('all')}
					>
						All {#if $reviewStats}({$reviewStats.total}){/if}
					</button>
					<button
						class="tab tab-high"
						class:active={$confidenceFilter === 'high'}
						aria-pressed={$confidenceFilter === 'high'}
						onclick={() => setFilter('high')}
					>
						High {#if $reviewStats}({$reviewStats.by_confidence.high}){/if}
					</button>
					<button
						class="tab tab-medium"
						class:active={$confidenceFilter === 'medium'}
						aria-pressed={$confidenceFilter === 'medium'}
						onclick={() => setFilter('medium')}
					>
						Medium {#if $reviewStats}({$reviewStats.by_confidence.medium}){/if}
					</button>
					<button
						class="tab tab-low"
						class:active={$confidenceFilter === 'low'}
						aria-pressed={$confidenceFilter === 'low'}
						onclick={() => setFilter('low')}
					>
						Low {#if $reviewStats}({$reviewStats.by_confidence.low}){/if}
					</button>
				</div>
			</div>
			<div class="header-right">
				{#if $reviewStats}
					<span class="review-progress"
						>{$reviewStats.total - $reviewStats.unreviewed}/{$reviewStats.total} units reviewed</span
					>
				{/if}
				<OperatorTokenSettings />
			</div>
		{:else if activePage === 'tasks'}
			<div class="header-center"></div>
			<div class="header-right">
				<button class="settings-btn" aria-label="Task summary dashboard" title="Task summary dashboard" onclick={() => { window.dispatchEvent(new CustomEvent('toggle-task-dashboard')); }}>
					<svg
						width="18"
						height="18"
						viewBox="0 0 24 24"
						fill="none"
						stroke="currentColor"
						stroke-width="1.5"
					>
						<rect x="3" y="3" width="7" height="7" rx="1" />
						<rect x="14" y="3" width="7" height="7" rx="1" />
						<rect x="3" y="14" width="7" height="7" rx="1" />
						<rect x="14" y="14" width="7" height="7" rx="1" />
					</svg>
				</button>
				<OperatorTokenSettings />
			</div>
		{:else}
			<div class="header-center"></div>
			<div class="header-right">
				<OperatorTokenSettings />
			</div>
		{/if}
	</header>
	<div role="alert">
		{#if $notice}
			<div class="notice">
				<span>{$notice}</span>
				<button onclick={clearNotice} aria-label="Dismiss message">Dismiss</button>
			</div>
		{/if}
	</div>
	<main class="main-content" id="main-content" tabindex="-1">
		{@render children()}
	</main>
	{#if activePage !== 'upload'}<UndoBar />{/if}
</div>

<style>
	.app-shell {
		display: flex;
		flex-direction: column;
		height: 100vh;
		height: 100dvh;
		overflow: hidden;
	}

	.header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		min-height: 64px;
		padding: var(--sm) var(--lg);
		flex-wrap: wrap;
		gap: var(--sm) var(--lg);
		background: var(--surface);
		border-bottom: 1px solid var(--gilt-line);
		flex-shrink: 0;
	}

	.header-left {
		display: flex;
		align-items: center;
		gap: var(--md);
		min-width: 0;
		flex-wrap: wrap;
	}

	.app-title {
		font: 600 27px/1.2 var(--reading);
		letter-spacing: -0.3px;
		white-space: nowrap;
	}

	.accent {
		color: var(--gilt);
	}

	.corpus-selector select {
		max-width: 100%;
		min-height: 38px;
		font-size: 13px;
		padding: var(--xs) var(--sm);
		background: var(--surface2);
		border: 1px solid var(--border);
		border-radius: 4px;
		color: var(--text);
	}

	.header-center {
		display: flex;
		align-items: center;
	}

	.confidence-tabs {
		display: flex;
		gap: var(--xs);
		height: 36px;
		align-items: center;
	}

	.tab {
		padding: var(--xs) var(--sm);
		font-size: 13px;
		color: var(--text-dim);
		border-bottom: 2px solid transparent;
		transition: color 150ms, border-color 150ms;
	}

	.tab:hover {
		color: var(--text);
	}

	.tab.active {
		color: var(--accent);
		border-bottom-color: var(--accent);
	}

	.tab-high.active {
		color: var(--green);
		border-bottom-color: var(--green);
	}

	.tab-medium.active {
		color: var(--orange);
		border-bottom-color: var(--orange);
	}

	.tab-low.active {
		color: var(--red);
		border-bottom-color: var(--red);
	}

	.header-right {
		display: flex;
		align-items: center;
		gap: var(--md);
	}

	.review-progress {
		font-size: 13px;
		color: var(--accent);
		white-space: nowrap;
	}

	.settings-btn {
		color: var(--text-dim);
		display: flex;
		align-items: center;
	}

	.settings-btn:hover {
		color: var(--text);
	}

	.notice {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--md);
		padding: var(--sm) var(--md);
		background: var(--surface2);
		border-bottom: 2px solid var(--red);
		font-size: 14px;
	}

	.notice button {
		flex-shrink: 0;
		padding: var(--xs) var(--sm);
		color: var(--accent);
	}

	.main-content {
		flex: 1;
		min-height: 0;
		min-width: 0;
		overflow: auto;
		position: relative;
	}

	.skip-link { position: fixed; top: -100px; left: var(--md); z-index: 100; padding: var(--sm); background: var(--bg); }
	.skip-link:focus { top: var(--md); }
	.corpus-selector { min-width: 0; max-width: 100%; }
	@media (max-width: 700px) {
		.header { padding: var(--sm) var(--md); }
		.header-left { flex: 1 1 100%; gap: var(--sm) var(--md); }
		.header-right { margin-left: auto; }
		.review-progress { white-space: normal; }
	}
</style>
