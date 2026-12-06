// AI Post Transformers Admin Dashboard
// Cloudflare Worker with inline HTML

import { ADMIN_RELEASE_TAG } from './release.js';
import {
  getAdminIdentity,
  ownerToken,
  generateSystemdService,
  generateSystemdTimer,
  generateEnvFile,
  generateInstallCommands,
} from './systemd.js';
import {
  CAPABILITIES,
  loadAdmins,
  saveAdmins,
  capabilitiesFor,
  hasCapability,
  validateAdminInput,
  upsertAdmin,
  removeAdmin,
  cfAccessConfigured,
  addToCFAccess,
  removeFromCFAccess,
} from './admins.js';

const GITHUB_REPO = 'mcgrof/ai-post-transformers';
const PODCAST_DOMAIN = 'https://podcast.do-not-panic.com';
const ADMIN_CANONICAL_HOST = 'admin.podcast.do-not-panic.com';
const WORKERS_DEV_SUFFIX = '.workers.dev';
// Hosts allowed without CF Access JWT (local dev, tests)
const DEV_HOSTS = new Set(['admin.test', 'localhost', '127.0.0.1']);
const PUBLISH_JOB_PROGRESS_STEPS = ['publish', 'viz', 'cover', 'site', 'verify'];

// Cloudflare Workers caps simultaneous open connections at 6 per
// request. Promise.all over 80+ R2 GETs blew past this limit and
// most fetches failed with "Response closed due to connection
// limit", which made getDrafts() error out and the page render
// with zero bucket drafts. Batching keeps concurrency under the cap.
const R2_PARALLEL_BATCH = 6;

async function batchedMap(items, fn, batchSize = R2_PARALLEL_BATCH) {
  const results = new Array(items.length);
  for (let i = 0; i < items.length; i += batchSize) {
    const batch = items.slice(i, i + batchSize);
    const batchResults = await Promise.all(batch.map(fn));
    for (let j = 0; j < batchResults.length; j++) {
      results[i + j] = batchResults[j];
    }
  }
  return results;
}

// ============================================================================
// STYLES - Dark theme matching dash.do-not-panic.com
// ============================================================================
const styles = `
:root {
  --bg-primary: #0d1117;
  --bg-secondary: #161b22;
  --bg-tertiary: #21262d;
  --bg-hover: #30363d;
  --border-color: #30363d;
  --text-primary: #e6edf3;
  --text-secondary: #8b949e;
  --text-muted: #6e7681;
  --accent: #58a6ff;
  --accent-hover: #79b8ff;
  --success: #3fb950;
  --warning: #d29922;
  --danger: #f85149;
  --purple: #a371f7;
  --gradient-start: #58a6ff;
  --gradient-end: #a371f7;
}

* {
  margin: 0;
  padding: 0;
  box-sizing: border-box;
}

body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif;
  background: var(--bg-primary);
  color: var(--text-primary);
  line-height: 1.6;
  min-height: 100vh;
}

a {
  color: var(--accent);
  text-decoration: none;
  transition: color 0.2s;
}

a:hover {
  color: var(--accent-hover);
}

.container {
  max-width: 1200px;
  margin: 0 auto;
  padding: 0 1.5rem;
}

/* Header */
header {
  background: var(--bg-secondary);
  border-bottom: 1px solid var(--border-color);
  padding: 1rem 0;
  position: sticky;
  top: 0;
  z-index: 100;
}

.header-content {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 1rem;
}

.brand-group {
  display: flex;
  align-items: center;
  gap: 0.9rem;
  flex-wrap: wrap;
}

.logo {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  font-weight: 600;
  font-size: 1.25rem;
}

.logo-icon {
  width: 36px;
  height: 36px;
  background: linear-gradient(135deg, var(--gradient-start), var(--gradient-end));
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 1.25rem;
}

.release-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.22rem 0.55rem;
  border: 1px solid var(--border-color);
  border-radius: 999px;
  background: var(--bg-tertiary);
  color: var(--text-secondary);
  font-size: 0.72rem;
  font-weight: 600;
  letter-spacing: 0.02em;
  cursor: pointer;
  user-select: none;
  transition: border-color 0.2s, color 0.2s, background 0.2s;
}

button.release-chip {
  appearance: none;
  -webkit-appearance: none;
  font: inherit;
}

.release-chip:hover {
  border-color: var(--accent);
  color: var(--text-primary);
}

nav {
  display: flex;
  gap: 0.25rem;
  flex-wrap: wrap;
}

nav a {
  padding: 0.5rem 1rem;
  border-radius: 6px;
  color: var(--text-secondary);
  font-size: 0.875rem;
  font-weight: 500;
  transition: all 0.2s;
}

nav a:hover {
  background: var(--bg-tertiary);
  color: var(--text-primary);
}

nav a.active {
  background: var(--bg-tertiary);
  color: var(--accent);
}

/* Main content */
main {
  padding: 2rem 0;
  min-height: calc(100vh - 140px);
}

h1 {
  font-size: 1.75rem;
  font-weight: 600;
  margin-bottom: 0.5rem;
}

h2 {
  font-size: 1.25rem;
  font-weight: 600;
  margin-bottom: 1rem;
  color: var(--text-primary);
}

.page-header {
  margin-bottom: 2rem;
}

.page-header p {
  color: var(--text-secondary);
}

/* Cards */
.card {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  padding: 1.5rem;
  margin-bottom: 1rem;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 1rem;
  gap: 1rem;
}

.card-title {
  font-size: 1.125rem;
  font-weight: 600;
  margin-bottom: 0.25rem;
}

.card-subtitle {
  color: var(--text-secondary);
  font-size: 0.875rem;
}

/* Stats grid */
.stats-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 1rem;
  margin-bottom: 2rem;
}

.stat-card {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  padding: 1.5rem;
  position: relative;
  overflow: hidden;
}

.stat-card::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 3px;
  background: linear-gradient(90deg, var(--gradient-start), var(--gradient-end));
}

.stat-value {
  font-size: 2.5rem;
  font-weight: 700;
  line-height: 1;
  margin-bottom: 0.5rem;
  background: linear-gradient(135deg, var(--text-primary), var(--text-secondary));
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}

.stat-label {
  color: var(--text-secondary);
  font-size: 0.875rem;
  font-weight: 500;
}

.stat-icon {
  position: absolute;
  right: 1rem;
  top: 50%;
  transform: translateY(-50%);
  font-size: 3rem;
  opacity: 0.1;
}

/* Quick links */
.quick-links {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
  gap: 1rem;
}

.quick-link {
  display: flex;
  align-items: center;
  gap: 1rem;
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  padding: 1.25rem;
  transition: all 0.2s;
}

.quick-link:hover {
  border-color: var(--accent);
  transform: translateY(-2px);
  box-shadow: 0 4px 12px rgba(88, 166, 255, 0.15);
}

.quick-link-icon {
  width: 48px;
  height: 48px;
  background: var(--bg-tertiary);
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 1.5rem;
}

.quick-link-text h3 {
  font-size: 1rem;
  font-weight: 600;
  margin-bottom: 0.25rem;
}

.quick-link-text p {
  color: var(--text-secondary);
  font-size: 0.813rem;
}

/* Buttons */
.btn {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.625rem 1rem;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 500;
  cursor: pointer;
  border: none;
  transition: all 0.2s;
}

.btn-primary {
  background: var(--accent);
  color: white;
}

.btn-primary:hover {
  background: var(--accent-hover);
}

.btn-success {
  background: var(--success);
  color: white;
}

.btn-success:hover {
  background: #46c35f;
}

.btn-danger {
  background: transparent;
  color: var(--danger);
  border: 1px solid var(--danger);
}

.btn-danger:hover {
  background: var(--danger);
  color: white;
}

.btn-secondary {
  background: var(--bg-tertiary);
  color: var(--text-primary);
  border: 1px solid var(--border-color);
}

.btn-secondary:hover {
  background: var(--bg-hover);
}

.btn-sm {
  padding: 0.375rem 0.75rem;
  font-size: 0.75rem;
}

.btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* Forms */
.form-group {
  margin-bottom: 1.25rem;
}

label {
  display: block;
  margin-bottom: 0.5rem;
  font-weight: 500;
  font-size: 0.875rem;
}

input[type="text"],
input[type="url"],
textarea,
select {
  width: 100%;
  padding: 0.75rem 1rem;
  background: var(--bg-tertiary);
  border: 1px solid var(--border-color);
  border-radius: 6px;
  color: var(--text-primary);
  font-size: 0.875rem;
  transition: border-color 0.2s;
}

input:focus,
textarea:focus,
select:focus {
  outline: none;
  border-color: var(--accent);
}

textarea {
  resize: vertical;
  min-height: 120px;
  font-family: inherit;
}

/* Draft list */
.draft-list {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.draft-item {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  padding: 1.5rem;
  transition: border-color 0.2s;
}

.draft-item:hover {
  border-color: var(--bg-hover);
}

.draft-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 1rem;
  flex-wrap: wrap;
  gap: 1rem;
}

.draft-title {
  font-size: 1.125rem;
  font-weight: 600;
}

.draft-meta {
  display: flex;
  gap: 1rem;
  flex-wrap: wrap;
  margin-bottom: 0.75rem;
}

.draft-meta span {
  color: var(--text-secondary);
  font-size: 0.813rem;
  display: flex;
  align-items: center;
  gap: 0.375rem;
}

.draft-description {
  color: var(--text-secondary);
  font-size: 0.875rem;
  margin-bottom: 1rem;
  line-height: 1.5;
}

.draft-description .card-sources,
.draft-desc-wrap .card-sources {
  margin-top: 1rem;
  padding-top: 0.75rem;
  border-top: 1px solid var(--border-color);
  font-size: 0.82rem;
  color: var(--text-secondary);
  line-height: 1.75;
}

.draft-description .card-sources a,
.draft-desc-wrap .card-sources a {
  color: var(--accent);
  word-break: break-all;
  text-decoration: none;
}

.draft-description .card-sources a:hover,
.draft-desc-wrap .card-sources a:hover {
  text-decoration: underline;
}

.draft-actions {
  display: flex;
  gap: 0.75rem;
  flex-wrap: wrap;
}

/* Audio player */
.audio-player {
  width: 100%;
  margin: 1rem 0;
  border-radius: 8px;
  background: var(--bg-tertiary);
}

audio {
  width: 100%;
  height: 40px;
}

audio::-webkit-media-controls-panel {
  background: var(--bg-tertiary);
}

/* Queue items */
.queue-list {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}

.queue-item {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  overflow: hidden;
  transition: border-color 0.2s;
}

.queue-item:hover {
  border-color: var(--bg-hover);
}

.queue-item-header {
  padding: 1.25rem;
  cursor: pointer;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
}

.queue-item-main {
  flex: 1;
  min-width: 0;
}

.queue-item-title {
  font-weight: 600;
  margin-bottom: 0.375rem;
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.queue-item-source {
  color: var(--text-secondary);
  font-size: 0.813rem;
}

.queue-item-score {
  background: linear-gradient(135deg, var(--gradient-start), var(--gradient-end));
  color: white;
  padding: 0.375rem 0.75rem;
  border-radius: 20px;
  font-weight: 600;
  font-size: 0.875rem;
  white-space: nowrap;
}

.queue-item-body {
  padding: 0 1.25rem 1.25rem;
  display: none;
  border-top: 1px solid var(--border-color);
}

.queue-item.expanded .queue-item-body {
  display: block;
  padding-top: 1.25rem;
}

.queue-item-abstract {
  color: var(--text-secondary);
  font-size: 0.875rem;
  line-height: 1.6;
  margin-bottom: 1rem;
}

.score-breakdown {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 0.75rem;
  margin-bottom: 1rem;
}

.score-item {
  background: var(--bg-tertiary);
  padding: 0.75rem;
  border-radius: 8px;
  font-size: 0.813rem;
}

.score-item-label {
  color: var(--text-secondary);
  margin-bottom: 0.25rem;
}

.score-item-value {
  font-weight: 600;
}

/* Badges */
.badge {
  display: inline-flex;
  align-items: center;
  padding: 0.25rem 0.625rem;
  border-radius: 12px;
  font-size: 0.75rem;
  font-weight: 500;
  background: var(--bg-tertiary);
  color: var(--text-secondary);
}

.badge-success {
  background: rgba(63, 185, 80, 0.15);
  color: var(--success);
}

.badge-warning {
  background: rgba(210, 153, 34, 0.15);
  color: var(--warning);
}

.badge-danger {
  background: rgba(248, 81, 73, 0.15);
  color: var(--danger);
}

.badge-purple {
  background: rgba(163, 113, 247, 0.15);
  color: var(--purple);
}

.badge-blue {
  background: rgba(88, 166, 255, 0.15);
  color: var(--accent);
}

.badges {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.75rem;
}

/* Submissions */
.submission-item {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 1rem 1.25rem;
  margin-bottom: 0.75rem;
}

.submission-url {
  word-break: break-all;
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 0.813rem;
  color: var(--accent);
  margin-bottom: 0.5rem;
}

.submission-time {
  color: var(--text-muted);
  font-size: 0.75rem;
}

/* Issues */
.issue-item {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  padding: 1.25rem;
  margin-bottom: 0.75rem;
  transition: border-color 0.2s;
}

.issue-item:hover {
  border-color: var(--bg-hover);
}

.issue-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 1rem;
  margin-bottom: 0.75rem;
}

.issue-title {
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.issue-title a {
  color: var(--text-primary);
}

.issue-title a:hover {
  color: var(--accent);
}

.issue-number {
  color: var(--text-muted);
  font-weight: normal;
}

.issue-labels {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.issue-label {
  padding: 0.125rem 0.5rem;
  border-radius: 12px;
  font-size: 0.75rem;
  font-weight: 500;
}

.issue-meta {
  color: var(--text-secondary);
  font-size: 0.813rem;
}

.issue-actions {
  display: flex;
  gap: 0.5rem;
  margin-top: 0.75rem;
}

/* Empty state */
.empty-state {
  text-align: center;
  padding: 3rem 1rem;
  color: var(--text-secondary);
}

.empty-state-icon {
  font-size: 3rem;
  margin-bottom: 1rem;
  opacity: 0.5;
}

.empty-state h3 {
  margin-bottom: 0.5rem;
  color: var(--text-primary);
}

/* Loading */
.loading {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 3rem;
  color: var(--text-secondary);
}

.spinner {
  width: 24px;
  height: 24px;
  border: 2px solid var(--border-color);
  border-top-color: var(--accent);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
  margin-right: 0.75rem;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

/* Toast notifications */
.toast-container {
  position: fixed;
  bottom: 1.5rem;
  right: 1.5rem;
  z-index: 1000;
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}

.toast {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 1rem 1.25rem;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.3);
  display: flex;
  align-items: center;
  gap: 0.75rem;
  animation: slideIn 0.3s ease;
  max-width: 350px;
}

.toast-success {
  border-left: 3px solid var(--success);
}

.toast-error {
  border-left: 3px solid var(--danger);
}

@keyframes slideIn {
  from {
    transform: translateX(100%);
    opacity: 0;
  }
  to {
    transform: translateX(0);
    opacity: 1;
  }
}

/* Modal */
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.75);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
  padding: 1rem;
}

.modal {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  padding: 1.5rem;
  max-width: 500px;
  width: 100%;
  max-height: 90vh;
  overflow-y: auto;
}

.modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1.25rem;
}

.modal-title {
  font-size: 1.125rem;
  font-weight: 600;
}

.modal-close {
  background: none;
  border: none;
  color: var(--text-secondary);
  font-size: 1.5rem;
  cursor: pointer;
  padding: 0;
  line-height: 1;
}

.modal-close:hover {
  color: var(--text-primary);
}

.modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 0.75rem;
  margin-top: 1.5rem;
}

/* Responsive */
@media (max-width: 768px) {
  .header-content {
    flex-direction: column;
    align-items: flex-start;
  }

  nav {
    width: 100%;
    overflow-x: auto;
  }

  .stats-grid {
    grid-template-columns: repeat(2, 1fr);
  }

  .stat-value {
    font-size: 2rem;
  }

  .draft-header {
    flex-direction: column;
  }

  .draft-actions {
    width: 100%;
  }

  .draft-actions .btn {
    flex: 1;
    justify-content: center;
  }

  h1 {
    font-size: 1.5rem;
  }
}

@media (max-width: 480px) {
  .stats-grid {
    grid-template-columns: 1fr;
  }

  .container {
    padding: 0 1rem;
  }

  main {
    padding: 1.5rem 0;
  }
}

/* Footer */
footer {
  background: var(--bg-secondary);
  border-top: 1px solid var(--border-color);
  padding: 1.5rem 0;
  margin-top: auto;
}

.footer-content {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 1rem;
  font-size: 0.813rem;
  color: var(--text-secondary);
}

.footer-links {
  display: flex;
  gap: 1.5rem;
}

/* Expand icon */
.expand-icon {
  transition: transform 0.2s;
  color: var(--text-muted);
}

.queue-item.expanded .expand-icon {
  transform: rotate(180deg);
}
`;

// ============================================================================
// HTML TEMPLATES
// ============================================================================
function baseHTML(title, content, activePage, navContext = {}) {
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>${title} - AI Post Transformers Admin (${ADMIN_RELEASE_TAG})</title>
  <style>${styles}
    .conference-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 1rem; }
    .conference-card { display: block; padding: 1.25rem; background: var(--surface); border: 1px solid var(--border); border-radius: 8px; text-decoration: none; color: inherit; transition: border-color 0.2s; }
    .conference-card:hover { border-color: var(--accent); }
    .conf-badge { display: inline-block; background: #c9302c; color: white; padding: 2px 8px; border-radius: 4px; font-size: 0.7rem; font-weight: 700; letter-spacing: 0.5px; margin-bottom: 8px; }
    .conference-card h3 { margin: 4px 0; font-size: 1.1rem; }
    .conference-card p { color: var(--text-secondary); font-size: 0.813rem; margin: 4px 0; }
    .conf-count { color: var(--accent); font-size: 0.813rem; font-weight: 600; }
</style>
</head>
<body>
  <header>
    <div class="container">
      <div class="header-content">
        <div class="brand-group">
          <a href="/" class="logo">
            <div class="logo-icon">🎙️</div>
            <span>Admin Dashboard</span>
          </a>
          <button type="button" class="release-chip" data-release="${ADMIN_RELEASE_TAG}" onclick="copyReleaseTag(event)" title="Copy release tag to clipboard" aria-label="Copy release tag to clipboard"><span aria-hidden="true">📋</span><span>${ADMIN_RELEASE_TAG}</span></button>
        </div>
        <nav>
          <a href="/"${activePage === 'dashboard' ? ' class="active"' : ''}>Dashboard</a>
          <a href="/drafts"${activePage === 'drafts' ? ' class="active"' : ''}>Drafts</a>
          <a href="/queue"${activePage === 'queue' ? ' class="active"' : ''}>Queue</a>
          <a href="/conferences"${activePage === 'conferences' ? ' class="active"' : ''}>Conferences</a>
          <a href="/submit"${activePage === 'submit' ? ' class="active"' : ''}>Submit</a>
          <a href="/issues"${activePage === 'issues' ? ' class="active"' : ''}>Issues</a>
          <a href="/automation"${activePage === 'automation' ? ' class="active"' : ''}>Automation</a>
          ${navContext.hasPrivateDrafts ? `<a href="/private-drafts"${activePage === 'private-drafts' ? ' class="active"' : ''}>Private Drafts</a>` : ''}
          <a href="/private-podcasts"${activePage === 'private-podcasts' ? ' class="active"' : ''}>Private Podcasts</a>
          ${navContext.canManageAdmins ? `<a href="/admins"${activePage === 'admins' ? ' class="active"' : ''}>Admins</a>` : ''}
        </nav>
      </div>
    </div>
  </header>
  <main>
    <div class="container">
      ${content}
    </div>
  </main>
  <footer>
    <div class="container">
      <div class="footer-content">
        <span>AI Post Transformers Admin · ${ADMIN_RELEASE_TAG}</span>
        <div class="footer-links">
          <a href="https://podcast.do-not-panic.com" target="_blank">Main Site</a>
          <a href="https://github.com/${GITHUB_REPO}" target="_blank">GitHub</a>
        </div>
      </div>
    </div>
  </footer>
  <div id="toast-container" class="toast-container"></div>
  <script>${clientScript}</script>
</body>
</html>`;
}

function dashboardPage(stats) {
  return `
    <div class="page-header">
      <h1>Dashboard</h1>
      <p>Overview of your podcast administration</p>
    </div>

    <div class="stats-grid">
      <div class="stat-card">
        <div class="stat-value">${stats.pendingDrafts}</div>
        <div class="stat-label">Pending Drafts</div>
        <div class="stat-icon">📋</div>
      </div>
      <div class="stat-card">
        <div class="stat-value">${stats.queueSize}</div>
        <div class="stat-label">Queue Size</div>
        <div class="stat-icon">📚</div>
      </div>
      <div class="stat-card">
        <div class="stat-value">${stats.submissions}</div>
        <div class="stat-label">Submissions</div>
        <div class="stat-icon">📨</div>
      </div>
      <div class="stat-card">
        <div class="stat-value">${stats.openIssues}</div>
        <div class="stat-label">Open Issues</div>
        <div class="stat-icon">💬</div>
      </div>
    </div>

    <h2>Quick Actions</h2>
    <div class="quick-links">
      <a href="/drafts" class="quick-link">
        <div class="quick-link-icon">🎧</div>
        <div class="quick-link-text">
          <h3>Review Drafts</h3>
          <p>Listen and approve pending episodes</p>
        </div>
      </a>
      <a href="/queue" class="quick-link">
        <div class="quick-link-icon">📰</div>
        <div class="quick-link-text">
          <h3>Editorial Queue</h3>
          <p>Browse papers ranked by relevance</p>
        </div>
      </a>
      <a href="/submit" class="quick-link">
        <div class="quick-link-icon">🔗</div>
        <div class="quick-link-text">
          <h3>Submit Papers</h3>
          <p>Add new papers for processing</p>
        </div>
      </a>
      <a href="/issues" class="quick-link">
        <div class="quick-link-icon">💡</div>
        <div class="quick-link-text">
          <h3>Community Issues</h3>
          <p>Review feedback and requests</p>
        </div>
      </a>
    </div>
  `;
}


function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// ── Display-title fallback for queue cards ────────────────────
// Opaque identifiers like "ep102" or bare draft stems should never
// be the primary label shown to the operator.  This helper walks a
// fallback chain until it finds something human-readable.
//
// Order:  enriched paper title → explicit title (if not opaque) →
//         URL-derived fallback → human-readable slug from key → generic label.
const OPAQUE_ID_RE = /^ep\d+$/i;
const DRAFT_STEM_RE = /^(\d{4}-\d{2}-\d{2}-)?(.*?)(-[a-f0-9]{4,8})?$/;

function humanizeSlug(slug) {
  if (!slug) return '';
  const m = slug.match(DRAFT_STEM_RE);
  const core = m ? m[2] : slug;
  if (!core) return '';
  return core.replace(/-/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
}

function titleFromUrl(item) {
  const url = (item.urls && item.urls[0]) || item.url || '';
  if (!url) return '';
  const arxiv = url.match(/(\d{4}\.\d{4,5})(?:v\d+)?/);
  if (arxiv) return `arXiv ${arxiv[1]}`;
  try {
    const u = new URL(url);
    const host = u.hostname.replace(/^www\./, '');
    const path = u.pathname && u.pathname !== '/' ? u.pathname : '';
    return `${host}${path}`;
  } catch {
    return url;
  }
}

function genericTitle(item) {
  if ((item.urls && item.urls.length) || item.url) return 'Submitted paper';
  if (item.draft_stem || (item.key || '').includes('draft')) return 'Draft episode';
  return 'Untitled';
}

function displayTitle(item) {
  // 1. Enriched paper title (from metadata enrichment on first URL)
  if (item.metadata) {
    const urls = item.urls || [];
    for (const u of urls) {
      const m = item.metadata[u];
      if (m && m.enrichment_status === 'done' && m.title) return m.title;
    }
  }
  // 2. Explicit title if it's not an opaque ID
  if (item.title && !OPAQUE_ID_RE.test(item.title)) return item.title;
  // 3. URL-derived human fallback (better than opaque internal ids)
  const urlTitle = titleFromUrl(item);
  if (urlTitle) return urlTitle;
  // 4. Human-readable slug derived from key or draft_stem, but not opaque ids
  const stem = item.draft_stem || item.key || '';
  const base = stem.split('/').pop().replace(/\.\w+$/, '');
  if (base && !OPAQUE_ID_RE.test(base)) {
    const friendly = humanizeSlug(base);
    if (friendly && !OPAQUE_ID_RE.test(friendly.replace(/\s+/g, ''))) return friendly;
  }
  // 5. Generic human fallback only — never expose opaque ids as main label
  return genericTitle(item);
}

function splitDraftSources(text) {
  const raw = String(text || '');
  const match = raw.match(/(?:\n\s*Sources:\s*\n?|Sources:\s*)/i);
  if (!match) {
    return { body: raw.trim(), sources: '' };
  }
  const idx = match.index || 0;
  return {
    body: raw.slice(0, idx).trim(),
    sources: raw.slice(idx + match[0].length).trim(),
  };
}

function formatDraftSourcesHtml(sourcesRaw, preview = false) {
  if (!sourcesRaw) return '';
  let body = String(sourcesRaw || '');
  body = body.replace(/(\d+\.\s)/g, '\n$1');
  body = body.replace(/(https?:\/\/)/g, '\n$1');
  body = body.replace(/[ 	]+/g, ' ');
  body = body.replace(/\n\s*/g, '\n').trim();

  const lines = body.split(/\n+/).map(line => line.trim()).filter(Boolean);
  const rendered = [];
  let pendingTitle = null;
  let sourceCount = 0;

  function flushTitle() {
    if (pendingTitle) {
      rendered.push(escapeHtml(pendingTitle.trim()));
      pendingTitle = null;
      sourceCount += 1;
    }
  }

  for (const line of lines) {
    if (/^https?:\/\//i.test(line)) {
      flushTitle();
      const urls = line.match(/https?:\/\/[^\s,)]+/g) || [];
      for (const url of urls) {
        const esc = escapeHtml(url);
        rendered.push('<a href="' + esc + '" target="_blank" rel="noopener noreferrer">' + esc + '</a>');
      }
      if (urls.length > 1) sourceCount += urls.length - 1;
      continue;
    }
    if (/^\d+\.\s/.test(line)) {
      flushTitle();
      pendingTitle = line;
      continue;
    }
    if (pendingTitle) pendingTitle += ' ' + line;
    else {
      rendered.push(escapeHtml(line));
      sourceCount += 1;
    }
  }
  flushTitle();

  const visible = preview ? rendered.slice(0, 4) : rendered;
  const label = preview && sourceCount > 0 ? 'Sources (' + sourceCount + ')' : 'Sources:';
  return '<div class="card-sources"><strong>' + label + '</strong><br><br>' + visible.join('<br>') + '</div>';
}

function formatDraftDescription(desc, preview = false) {
  const text = String(desc || 'No description available');
  const parts = splitDraftSources(text);
  const bodyText = preview && parts.body.length > 220 ? parts.body.slice(0, 220).trimEnd() + '...' : parts.body;

  let html = escapeHtml(bodyText).replace(/\n/g, '<br>');
  html = html.replace(/(<br>\s*){3,}/g, '<br><br>');
  if (parts.sources) {
    html += formatDraftSourcesHtml(parts.sources, preview);
  }
  return html;
}

function toggleDraftDescription(btn) {
  const wrap = btn.closest('.draft-description, .draft-desc-wrap');
  if (!wrap) return;
  const preview = wrap.querySelector('.desc-preview');
  const full = wrap.querySelector('.desc-full');
  const showingFull = full && full.style.display !== 'none';
  if (preview) preview.style.display = showingFull ? 'block' : 'none';
  if (full) full.style.display = showingFull ? 'none' : 'block';
  btn.textContent = showingFull ? 'Show more' : 'Show less';
}


function publishJobBadgeClass(state) {
  switch (state) {
    case 'approved_for_publish':
    case 'publish_completed':
      return 'badge-success';
    case 'publish_claimed':
    case 'publish_running':
      return 'badge-blue';
    case 'publish_failed':
    case 'publish_rejected':
      return 'badge-danger';
    case 'publish_released':
      return 'badge-warning';
    default:
      return 'badge-pending';
  }
}

function publishJobStateLabel(job) {
  if (!job || !job.state) return 'Pending Review';
  switch (job.state) {
    case 'approved_for_publish': return 'Approved for Publish';
    case 'publish_claimed': return 'Claimed for Publish';
    case 'publish_running': return 'Publishing';
    case 'publish_completed': return 'Published';
    case 'publish_failed': return 'Publish Failed';
    case 'publish_rejected': return 'Rejected';
    case 'publish_released': return 'Ready to Reclaim';
    default: return job.state.replace(/_/g, ' ');
  }
}

function renderPublishJobSummary(job) {
  if (!job) return '';
  const parts = [];
  parts.push('<div style="margin-top:0.5rem;font-size:0.77rem;color:var(--text-secondary)">Publish state: <strong style="color:var(--text-primary)">' + escapeHtml(publishJobStateLabel(job)) + '</strong></div>');
  if (job.claimed_by && job.claimed_by.name) {
    parts.push('<div style="font-size:0.74rem;color:var(--text-secondary)">Claimed by: ' + escapeHtml(job.claimed_by.name) + '</div>');
  }
  if (job.error && job.error.step) {
    const msg = job.error.message || 'Publish step failed';
    parts.push('<div style="font-size:0.74rem;color:var(--danger)">Last error: ' + escapeHtml(job.error.step + ' — ' + msg) + '</div>');
  }
  return parts.join('');
}


function buildSubmissionDraftDescription(sub) {
  const meta = sub.metadata || {};
  const urls = sub.urls || [];
  let summary = '';
  const sources = [];
  for (const u of urls) {
    const m = meta[u];
    if (!summary && m && m.enrichment_status === 'done' && m.summary) {
      summary = String(m.summary).trim();
    }
    if (m && m.enrichment_status === 'done' && m.title) {
      sources.push(`${sources.length + 1}. ${m.title}
   ${u}`);
    } else {
      sources.push(`${sources.length + 1}. ${u}`);
    }
  }
  if (sources.length === 0) return summary;
  return summary ? `${summary}\n\nSources:\n${sources.join('\n')}` : `Sources:\n${sources.join('\n')}`;
}

// Admin-only draft identifier badge: the numeric episode id (how we
// refer to a draft when talking about it) plus the 6-char content hash
// from its stem (which pins the exact regenerated version, so we can
// tell whether the right version of a draft is up). This is never shown
// on public output — only on the authenticated admin review page.
function draftVersionTag(draft) {
  const src = draft.key || draft.draft_stem || draft.draft_key
    || draft.basename || draft.filename || '';
  const m = String(src).match(/-([0-9a-f]{6})(?:\.[a-z0-9]+)?$/i);
  const parts = [];
  const id = draft.episodeId != null ? draft.episodeId
    : (draft.id != null ? draft.id : null);
  if (id !== null && id !== '') parts.push('ID ' + id);
  if (m) parts.push(m[1]);
  if (parts.length === 0) return '';
  return ' <span style="font-family:ui-monospace,SFMono-Regular,monospace;'
    + 'font-size:0.7rem;color:var(--text-secondary);'
    + 'background:var(--bg-tertiary);border:1px solid var(--border-color);'
    + 'border-radius:4px;padding:1px 6px;margin-left:6px" '
    + 'title="admin-only draft id / version hash — never shown publicly">'
    + parts.join(' · ') + '</span>';
}

function renderDraftActionButtons(draft) {
  const job = draft.publish_job || null;
  const state = job && job.state ? job.state : null;
  const locked = ['approved_for_publish', 'publish_claimed', 'publish_running', 'publish_completed'].includes(state);
  const approveLabel = locked ? '✓ Approved' : '✓ Approve';
  const approveAttrs = locked ? ' disabled style="opacity:0.65;cursor:not-allowed"' : '';
  let buttons = '<button class="btn btn-success" onclick="approveDraft(\'' + draft.key + '\')"' + approveAttrs + '>' + approveLabel + '</button>'
    + '<button class="btn btn-danger" onclick="openRejectModal(\'' + draft.key + '\')">✕ Reject</button>';

  // Move to Private — downgrades the draft to an owner-only episode.
  // Uses the existing save_private action which creates a publish
  // job with visibility=private, owner=current admin.
  if (!locked) {
    buttons += '<button class="btn btn-secondary" onclick="moveDraftToPrivate(\'' + escapeHtml(draft.key) + '\')" style="font-size:0.75rem;color:var(--purple,#a371f7);border-color:var(--purple,#a371f7)">🔒 Move to Private</button>';
  }

  // Edit button — metadata loaded from draftMetadata JS object, not inline
  buttons += '<button class="btn btn-secondary" onclick="openEditModal(\'' + escapeHtml(draft.key) + '\')" style="font-size:0.75rem">✏️ Edit</button>';

  // Regenerate new version button
  if (draft.episode_key) {
    buttons += '<button class="btn btn-secondary" onclick="openRegenerateModal(\'' + escapeHtml(draft.key) + '\', \'' + escapeHtml(draft.episode_key) + '\')" style="font-size:0.75rem">🔄 New Version</button>';
  }

  // Version history button
  if (draft.episode_key) {
    buttons += '<button class="btn btn-secondary" onclick="showVersionHistory(\'' + escapeHtml(draft.episode_key) + '\')" style="font-size:0.75rem">📋 Versions</button>';
  }

  return buttons;
}

function renderRejectModal() {
  return `
    <div id="reject-modal" class="modal-overlay" style="display: none;">
      <div class="modal">
        <div class="modal-header">
          <h3 class="modal-title">Reject Draft</h3>
          <button class="modal-close" onclick="closeRejectModal()">&times;</button>
        </div>
        <div class="form-group">
          <label for="reject-reason">Reason for rejection</label>
          <textarea id="reject-reason" placeholder="Enter the reason for rejecting this draft..."></textarea>
        </div>
        <div class="modal-footer">
          <button class="btn btn-secondary" onclick="closeRejectModal()">Cancel</button>
          <button class="btn btn-danger" onclick="confirmReject()">Reject Draft</button>
        </div>
      </div>
    </div>
    <div id="edit-modal" class="modal-overlay" style="display: none;">
      <div class="modal">
        <div class="modal-header">
          <h3 class="modal-title">Edit Draft</h3>
          <button class="modal-close" onclick="closeEditModal()">&times;</button>
        </div>
        <div class="form-group">
          <label for="edit-title">Title</label>
          <input type="text" id="edit-title" style="width:100%;padding:0.5rem;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;color:var(--text-primary)" />
        </div>
        <div class="form-group">
          <label for="edit-description">Description</label>
          <textarea id="edit-description" rows="6" style="width:100%;padding:0.5rem;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;color:var(--text-primary)"></textarea>
        </div>
        <div class="modal-footer">
          <button class="btn btn-secondary" onclick="closeEditModal()">Cancel</button>
          <button class="btn btn-success" onclick="confirmEditDraft()">Save Changes</button>
        </div>
      </div>
    </div>
    <div id="regenerate-modal" class="modal-overlay" style="display: none;">
      <div class="modal">
        <div class="modal-header">
          <h3 class="modal-title">Generate New Version</h3>
          <button class="modal-close" onclick="closeRegenerateModal()">&times;</button>
        </div>
        <p style="color:var(--text-secondary);font-size:0.85rem;margin-bottom:0.75rem">
          Create a new revision of this episode. The new version will use the same source papers
          and can incorporate context from newly published public episodes.
        </p>
        <div class="form-group">
          <label for="regenerate-focus">Focus / guidance for the new version (optional)</label>
          <textarea id="regenerate-focus" rows="4" placeholder="What should change or improve in this version? E.g.: 'Incorporate the newly published follow-up paper on X' or 'Emphasize the practical applications more'" style="width:100%;padding:0.5rem;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;color:var(--text-primary)"></textarea>
        </div>
        <div class="form-group" style="margin-top:0.75rem">
          <label for="regenerate-reference-episodes">Reference published episodes (optional)</label>
          <textarea id="regenerate-reference-episodes" rows="3" placeholder="One episode title per line. The hosts will be told to reference these prior episodes by title when relevant. Example:&#10;Context Rot: Why a Million Tokens Isn't Memory&#10;Recursive Language Models for Arbitrarily Long Contexts" style="width:100%;padding:0.5rem;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;color:var(--text-primary);font-size:0.813rem"></textarea>
          <p style="color:var(--text-muted,#8b949e);font-size:0.75rem;margin-top:4px">
            Use this when a newly released public episode should inform
            the new version. Per our rules, prior episodes are referenced
            by title only — never by number and never if private.
          </p>
        </div>
        <div class="modal-footer">
          <button class="btn btn-secondary" onclick="closeRegenerateModal()">Cancel</button>
          <button class="btn btn-success" onclick="confirmRegenerate()">Create New Version</button>
        </div>
      </div>
    </div>
    <div id="versions-modal" class="modal-overlay" style="display: none;">
      <div class="modal" style="max-width:700px">
        <div class="modal-header">
          <h3 class="modal-title">Version History</h3>
          <button class="modal-close" onclick="closeVersionsModal()">&times;</button>
        </div>
        <div id="versions-container" style="max-height:60vh;overflow-y:auto">
          <div class="loading"><div class="spinner"></div> Loading versions...</div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-secondary" onclick="closeVersionsModal()">Close</button>
        </div>
      </div>
    </div>
  `;
}

function draftsPageWithData(data, subsData) {
  const drafts = data.drafts || [];

  // Merge draft_generated submissions that have audio available.
  // These are submissions whose generation completed and produced a
  // draft_stem but whose MP3 may not yet be in PODCAST_BUCKET (e.g.
  // still on local disk).  Show them so the operator can review.
  //
  // Exclude submissions with status 'published' — they are done.
  // SAFETY INVARIANT: Private submissions must NEVER appear on the
  // public drafts review page. Build a set of private draft stems +
  // filenames so we can filter them out of both the bucket-listing
  // path and the submission-card fallback path.
  const allSubs = ((subsData && subsData.submissions) || []);
  const privateSubmissionStems = new Set();
  for (const s of allSubs) {
    if (s.visibility !== 'private') continue;
    if (s.draft_stem) {
      privateSubmissionStems.add(s.draft_stem);
      privateSubmissionStems.add(`${s.draft_stem}.mp3`);
      const stemBase = s.draft_stem.split('/').pop();
      if (stemBase) privateSubmissionStems.add(stemBase);
    }
  }

  const draftGeneratedSubs = allSubs
    .filter(s => s.status === 'draft_generated' || s.status === 'approved_for_publish')
    // Hard-filter any private submission from the drafts page.
    .filter(s => s.visibility !== 'private');

  // Build a lookup of completed publish jobs from the bucket drafts
  // (data.all_drafts includes both active and filtered-out drafts
  // with their publish_job summaries).  This lets us suppress
  // submission cards whose episode is already published even when the
  // submission status was never advanced to 'published'.
  const completedDraftStems = new Set();
  for (const d of (data.all_drafts || data.drafts || [])) {
    if (d.publish_job && d.publish_job.state === 'publish_completed' && d.key) {
      // Store both the full key and the stem basename so matching
      // works regardless of whether the submission carries the full
      // path or just the filename.
      completedDraftStems.add(d.key);
      const stem = d.key.replace(/\.mp3$/, '').split('/').pop();
      if (stem) completedDraftStems.add(stem);
    }
  }

  // Build a lookup from stemBase -> bucket draft (any state) so
  // submission cards can borrow the rich title + description from
  // the manifest if the bucket draft was filtered out for some
  // unrelated reason. Without this, a submission whose bucket
  // draft got dropped renders as just "Sources: <URL>" with no
  // title or description — exactly the "fucked up" rendering
  // the user reported for the LightGBM draft.
  const bucketDraftByStem = new Map();
  for (const d of (data.all_drafts || data.drafts || [])) {
    if (!d.key) continue;
    const stem = d.key.replace(/\.mp3$/, '').split('/').pop();
    if (stem) bucketDraftByStem.set(stem, d);
  }

  // Set of basenames that already exist as published episodes
  // (episodes/{basename}.mp3). A submission whose draft_stem points
  // at one of these is for an already-published episode and must
  // not render as a "pending" card. Without this, removing the
  // orphan bucket draft just lets the submission render as a fallback
  // card and the visible count stays the same.
  const publishedBasenames = new Set(data.published_basenames || []);


  // Build a set of draft keys already shown via the bucket listing
  // so we don't duplicate entries.
  const existingKeys = new Set(drafts.map(d => d.key));
  const submissionCards = draftGeneratedSubs
    .filter(s => {
      // If the submission's draft_stem matches an existing bucket draft,
      // skip it — the bucket version has richer metadata.
      if (!s.draft_stem) return true;
      const stemBase = s.draft_stem.split('/').pop();
      // Suppress submissions whose draft has a completed publish job.
      if (completedDraftStems.has(`${s.draft_stem}.mp3`) || completedDraftStems.has(stemBase)) {
        return false;
      }
      // Suppress submissions whose draft is already published as an
      // episodes/{basename}.mp3. These are orphan submission records
      // for old episodes that completed via the legacy publish path.
      if (stemBase && publishedBasenames.has(stemBase)) {
        return false;
      }
      return !drafts.some(d => d.key && d.key.includes(stemBase));
    })
    .map(s => {
      // If a manifest-backed bucket draft exists for this stem, use
      // its title/description even though the submission card is
      // rendering. The card path is the fallback layout, but the
      // METADATA should still come from the canonical source.
      const stemBase = s.draft_stem ? s.draft_stem.split('/').pop() : null;
      const bucketDraft = stemBase ? bucketDraftByStem.get(stemBase) : null;
      const manifestTitle = bucketDraft && bucketDraft.title;
      const manifestDescription = bucketDraft && bucketDraft.description;
      const _diagBase = `[card-diag stem=${stemBase} bucketDraft=${bucketDraft ? 'found' : 'MISSING'} manifestTitle=${manifestTitle ? 'set' : 'MISSING'} bucketByStemSize=${bucketDraftByStem.size} all_drafts=${(data.all_drafts||[]).length} drafts=${(data.drafts||[]).length} err=${data.error ? data.error.slice(0,80) : 'none'}]`;
      return {
        key: s.draft_stem ? `${s.draft_stem}.mp3` : s.key,
        title: manifestTitle || displayTitle(s),
        date: s.timestamp ? s.timestamp.substring(0, 10) : 'Unknown',
        duration: 'Unknown',
        description: (manifestDescription || buildSubmissionDraftDescription(s)) + '\n\n' + _diagBase,
        audioUrl: s.draft_stem
          ? `${PODCAST_DOMAIN}/${s.draft_stem}.mp3`
          : null,
        episodeId: bucketDraft ? bucketDraft.episodeId : null,
        publish_job: null,
        revision: bucketDraft ? bucketDraft.revision : null,
        _from_submission: true,
        _submission_status: s.status,
      };
    });

  // Filter out any bucket-listing draft whose submission was marked
  // private. This is the belt-and-suspenders half of the safety
  // invariant — even if generation uploaded the MP3 to drafts/, the
  // admin drafts page must never render it.
  const safeDrafts = drafts.filter(d => {
    if (!d.key) return true;
    if (privateSubmissionStems.has(d.key)) return false;
    const stem = d.key.replace(/\.mp3$/, '');
    if (privateSubmissionStems.has(stem)) return false;
    const base = stem.split('/').pop();
    if (base && privateSubmissionStems.has(base)) return false;
    return true;
  });

  const allDrafts = [...safeDrafts, ...submissionCards];

  if (allDrafts.length === 0) {
    return `<div class="page-header"><h1>Draft Review</h1><p>Review and approve pending episodes</p></div>
    <div class="empty-state"><div class="empty-state-icon">🎧</div><h3>No pending drafts</h3><p>All caught up!</p></div>`;
  }

  const cards = allDrafts.map(d => {
    const desc = d.description || '';
    const previewHtml = formatDraftDescription(desc, true);
    const fullHtml = formatDraftDescription(desc, false);
    const showToggle = desc.length > 220;
    return `
    <div class="card" style="margin-bottom:1.5rem">
      <div style="display:flex;justify-content:space-between;align-items:flex-start">
        <div>
          <h3 style="margin:0 0 4px">${escapeHtml(displayTitle(d))}${d.revision && d.revision > 1 ? ` <span style="font-size:0.75rem;color:var(--text-secondary);font-weight:normal">(v${d.revision})</span>` : ''}</h3>
          <div style="color:var(--text-secondary);font-size:0.813rem">
            📅 ${d.date || 'Unknown'} · ⏱️ ${d.duration || '~25 min'}${draftVersionTag(d)}
          </div>
        </div>
        <span class="badge ${publishJobBadgeClass(d.publish_job && d.publish_job.state)}">${publishJobStateLabel(d.publish_job)}</span>
      </div>
      ${renderPublishJobSummary(d.publish_job)}
      <div class="draft-desc-wrap" style="color:var(--text-secondary);font-size:0.875rem;margin:0.75rem 0;line-height:1.55">
        <div class="desc-preview">${previewHtml}</div>
        ${showToggle ? `<div class="desc-full" style="display:none">${fullHtml}</div><button type="button" onclick="toggleDraftDescription(this)" style="background:none;border:none;color:var(--accent);cursor:pointer;padding:0;font-size:0.8rem;margin-top:0.5rem">Show more</button>` : ''}
      </div>
      <div style="margin:0.75rem 0;display:flex;align-items:center;gap:4px">
        <button onclick="seekAudio(this,-60)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Rewind 1 min">⏪1m</button>
        <button onclick="seekAudio(this,-15)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Rewind 15s">⏪15s</button>
        <audio controls preload="metadata" style="flex:1;height:40px">
          <source src="${d.audioUrl}" type="audio/mpeg">
        </audio>
        <button onclick="seekAudio(this,15)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Forward 15s">15s⏩</button>
        <button onclick="seekAudio(this,60)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Forward 1 min">1m⏩</button>
      </div>
      <div style="display:flex;gap:8px;margin-top:0.75rem">
        ${renderDraftActionButtons(d)}
      </div>
    </div>
  `}).join('');

  const _gd = data._diag || {};
  const _pageDiag = `[page-diag list=${_gd.list_objects_count||0} mp3=${_gd.mp3_count||0} manifest=${_gd.manifest_drafts_count||0} sidecar=${_gd.sidecar_reads||0} pub=${_gd.published_basenames_count||0} active=${(data.drafts||[]).length} all=${(data.all_drafts||[]).length} err=${data.error || 'none'}]`;
  return `<div class="page-header"><h1>Draft Review</h1><p>${allDrafts.length} episodes pending review</p><p style="font-size:0.65rem;color:#888;font-family:monospace">${escapeHtml(_pageDiag)}</p></div>${cards}${renderRejectModal()}`;
}

function draftsPage() {
  return `
    <div class="page-header">
      <h1>Draft Episodes</h1>
      <p>Review and approve podcast drafts</p>
    </div>

    <div id="drafts-container">
      <div class="loading">
        <div class="spinner"></div>
        Loading drafts...
      </div>
    </div>

    ${renderRejectModal()}

    <script>
      loadDrafts();
    </script>
  `;
}




function submissionStatusBadge(status) {
  const map = {
    submitted:            { label: 'Submitted',        color: 'var(--accent)' },
    pending:              { label: 'Submitted',        color: 'var(--accent)' },
    generation_claimed:   { label: 'Claimed',          color: 'var(--warning)' },
    generation_running:   { label: 'Generating Draft', color: 'var(--warning)' },
    draft_generated:      { label: 'Draft Ready',      color: 'var(--success)' },
    generation_failed:    { label: 'Failed',           color: 'var(--danger)' },
    approved_for_publish: { label: 'Approved',         color: 'var(--purple)' },
    published:            { label: 'Published',        color: 'var(--success)' },
    rejected:             { label: 'Rejected',         color: 'var(--danger)' },
  };
  const info = map[status] || { label: status, color: 'var(--text-secondary)' };
  return `<span style="display:inline-block;padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:600;background:${info.color}22;color:${info.color}">${info.label}</span>`;
}

function renderSubmissionMetadata(sub) {
  const meta = sub.metadata || {};
  const urls = sub.urls || [];
  let html = '';
  for (const u of urls) {
    const m = meta[u];
    const short = u.length > 80 ? u.substring(0, 77) + '...' : u;
    const link = `<a href="${escapeHtml(u)}" target="_blank" style="color:var(--accent);text-decoration:none;font-size:0.813rem">`;

    if (m && m.enrichment_status === 'done' && m.title) {
      // Enriched: show title as link, date + summary snippet below
      html += `${link}<strong>${escapeHtml(m.title)}</strong></a>`;
      const parts = [];
      if (m.published) {
        parts.push(m.published.substring(0, 10));
      }
      if (m.arxiv_id) {
        parts.push(`arXiv:${m.arxiv_id}`);
      }
      if (parts.length > 0) {
        html += `<div style="font-size:0.7rem;color:var(--text-muted);margin-top:1px">${escapeHtml(parts.join(' · '))}</div>`;
      }
      if (m.summary) {
        const snippet = m.summary.length > 180 ? m.summary.substring(0, 177) + '...' : m.summary;
        html += `<div style="font-size:0.75rem;color:var(--text-secondary);margin-top:2px">${escapeHtml(snippet)}</div>`;
      }
    } else if (m && m.enrichment_status === 'pending') {
      // Pending enrichment
      html += `${link}${escapeHtml(short)}</a>`;
      html += `<div style="font-size:0.7rem;color:var(--text-muted);margin-top:1px;font-style:italic">⏳ Enriching metadata…</div>`;
    } else if (m && m.enrichment_status === 'failed') {
      // Failed enrichment — show URL with note
      html += `${link}${escapeHtml(short)}</a>`;
      html += `<div style="font-size:0.7rem;color:var(--text-muted);margin-top:1px">Metadata unavailable</div>`;
    } else {
      // No metadata at all or unsupported source
      html += `${link}${escapeHtml(short)}</a>`;
    }
    html += '<div style="margin-bottom:6px"></div>';
  }
  return html;
}

function renderSubmissionRow(sub) {
  const title = displayTitle(sub);
  const metaHtml = renderSubmissionMetadata(sub);
  const timeStr = new Date(sub.timestamp).toLocaleString();
  const badge = submissionStatusBadge(sub.status);
  const errorLine = sub.error
    ? `<div style="color:var(--danger);font-size:0.75rem;margin-top:4px">Error: ${escapeHtml(sub.error)}</div>`
    : '';
  const draftLine = sub.draft_stem
    ? `<div style="font-size:0.75rem;margin-top:4px;color:var(--text-secondary)">Draft: ${escapeHtml(sub.draft_stem)}</div>`
    : '';
  const retryBtn = sub.status === 'generation_failed' && sub.key
    ? `<button class="btn btn-secondary" onclick="retrySubmission('${escapeHtml(sub.key)}')" style="font-size:0.7rem;padding:3px 8px;margin-top:6px">🔄 Retry</button>`
    : '';
  const instrLine = sub.instructions
    ? `<div style="font-size:0.75rem;margin-top:4px;color:var(--text-secondary);font-style:italic">${escapeHtml(sub.instructions.substring(0, 120))}${sub.instructions.length > 120 ? '...' : ''}</div>`
    : '';
  const isPending = sub.status === 'submitted' || sub.status === 'pending';
  const claimedLine = sub.claimed_by
    ? `<div style="font-size:0.75rem;margin-top:4px;color:var(--text-secondary)">Assigned to: <strong style="color:var(--text-primary)">${escapeHtml(sub.claimed_by)}</strong></div>`
    : isPending
      ? `<div style="font-size:0.75rem;margin-top:4px;color:var(--text-muted)">Open — any generation worker can claim</div>`
      : '';

  return `
    <div style="padding:12px 0;border-bottom:1px solid var(--border)">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px">
        <div style="flex:1">
          <div style="font-weight:600;font-size:0.95rem;margin-bottom:6px">${escapeHtml(title)}</div>
          ${metaHtml}
          ${instrLine}
          ${claimedLine}
          ${errorLine}
          ${draftLine}
          ${retryBtn}
          <div style="color:var(--text-muted);font-size:0.75rem;margin-top:4px">${timeStr}</div>
        </div>
        <div style="text-align:right">
          ${badge}
        </div>
      </div>
    </div>`;
}

function queuePageWithData(data, subsData) {
  // Use sections (keyed by section name) rather than the flat papers array
  const papers = data.sections || {};
  const submissions = (subsData && subsData.submissions) || [];
  const sections = [
    {key: 'bridge', label: '🌉 Bridge Papers', desc: 'Papers connecting memory/storage with broader AI interest'},
    {key: 'public', label: '🌍 Public Interest', desc: 'High-impact papers for general AI audience'},
    {key: 'memory', label: '💾 Memory / Storage', desc: 'Papers directly relevant to memory and storage systems'},
    {key: 'monitor', label: '👀 Monitor', desc: 'Worth tracking, not yet podcast-ready'},
    {key: 'deferred', label: '⏸️ Deferred', desc: 'Pushed to next cycle'},
  ];

  let totalPapers = 0;
  sections.forEach(s => { totalPapers += (papers[s.key] || []).length; });

  // Partition submissions into generation-focused groups
  const pendingSubs = submissions.filter(s =>
    s.status === 'submitted' || s.status === 'pending'
  );
  const generatingSubs = submissions.filter(s =>
    ['generation_claimed', 'generation_running'].includes(s.status)
  );
  const failedSubs = submissions.filter(s =>
    s.status === 'generation_failed'
  );
  const draftReadySubs = submissions.filter(s =>
    s.status === 'draft_generated'
  );
  const generationPipelineCount = pendingSubs.length + generatingSubs.length + failedSubs.length;

  let html = `
    <div class="page-header" style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px">
      <div>
        <h1>Editorial Queue</h1>
        <p>${totalPapers} editorial papers · ${generationPipelineCount} in generation pipeline</p>
      </div>
      <div style="display:flex;gap:8px">
        <a href="https://podcast.do-not-panic.com/queue.html" target="_blank" class="btn btn-primary">📊 Full Queue ↗</a>
        <a href="/submit" class="btn btn-secondary">+ Submit</a>
      </div>
    </div>

    <div class="card">
      <label style="color:var(--text-secondary);font-size:0.813rem;display:block;margin-bottom:6px">Quick generate from URL:</label>
      <div style="display:flex;gap:8px">
        <input id="quick-gen-url" placeholder="https://arxiv.org/pdf/2401.12345" style="flex:1;padding:10px 14px;background:var(--background);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:0.875rem">
        <button id="quick-generate-btn" class="btn btn-success" onclick="quickGenerate(this)" style="white-space:nowrap">🎙️ Generate</button>
      </div>
    </div>`;

  // --- Pending generation section (submitted, not yet picked up) ---
  if (pendingSubs.length > 0) {
    html += `<div class="card" style="margin-top:1.5rem">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:1rem">
        <div>
          <h2 style="margin:0">⏳ Pending Generation <span style="color:var(--text-secondary);font-size:0.875rem;font-weight:400">(${pendingSubs.length})</span></h2>
          <p style="color:var(--text-secondary);font-size:0.813rem;margin:2px 0 0">Awaiting pickup by a generation worker — anyone with systemd timer can claim these</p>
        </div>
      </div>`;
    pendingSubs.forEach(sub => { html += renderSubmissionRow(sub); });
    html += '</div>';
  }

  // --- Active generation (claimed or running) ---
  if (generatingSubs.length > 0) {
    html += `<div class="card" style="margin-top:1.5rem">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:1rem">
        <div>
          <h2 style="margin:0">🔄 Generating <span style="color:var(--text-secondary);font-size:0.875rem;font-weight:400">(${generatingSubs.length})</span></h2>
          <p style="color:var(--text-secondary);font-size:0.813rem;margin:2px 0 0">A worker is actively generating these episodes</p>
        </div>
      </div>`;
    generatingSubs.forEach(sub => { html += renderSubmissionRow(sub); });
    html += '</div>';
  }

  // --- Draft ready (generated but not yet reviewed) — show compact
  //     banner pointing to the Drafts tab instead of duplicating rows.
  if (draftReadySubs.length > 0) {
    html += `<div class="card" style="margin-top:1.5rem">
      <div style="display:flex;justify-content:space-between;align-items:center">
        <div>
          <h2 style="margin:0">✅ Draft Ready <span style="color:var(--text-secondary);font-size:0.875rem;font-weight:400">(${draftReadySubs.length})</span></h2>
          <p style="color:var(--text-secondary);font-size:0.813rem;margin:2px 0 0">${draftReadySubs.length} draft${draftReadySubs.length > 1 ? 's' : ''} ready for review</p>
        </div>
        <a href="/drafts" class="btn btn-primary" style="white-space:nowrap">🎧 Review Drafts</a>
      </div>
    </div>`;
  }

  // --- Failed generation ---
  if (failedSubs.length > 0) {
    html += `<div class="card" style="margin-top:1.5rem">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:1rem">
        <div>
          <h2 style="margin:0">❌ Generation Failed <span style="color:var(--text-secondary);font-size:0.875rem;font-weight:400">(${failedSubs.length})</span></h2>
          <p style="color:var(--text-secondary);font-size:0.813rem;margin:2px 0 0">These submissions hit errors during generation</p>
        </div>
      </div>`;
    failedSubs.forEach(sub => { html += renderSubmissionRow(sub); });
    html += '</div>';
  }

  // Collect arXiv IDs from submissions that are past the editorial stage
  // so we can suppress them from the editorial queue (they're already handled).
  // This includes papers in any active generation state, not just published —
  // a paper being generated or with a ready draft doesn't need editorial action.
  const handledStatuses = [
    'submitted', 'pending',
    'generation_claimed', 'generation_running', 'draft_generated',
    'generation_failed',
    'approved_for_publish', 'published',
    'rejected',
  ];
  const handledArxivIds = new Set();
  submissions.filter(s => handledStatuses.includes(s.status)).forEach(s => {
    (s.urls || []).forEach(u => {
      const m = u.match(/(\d{4}\.\d{4,5})/);
      if (m) handledArxivIds.add(m[1]);
    });
  });

  sections.forEach(s => {
    const allItems = papers[s.key] || [];
    // Filter out papers that already have a published or approved submission
    const items = allItems.filter(p =>
      !p.arxiv_id || !handledArxivIds.has(p.arxiv_id)
    );
    if (items.length === 0) return;

    html += `<div class="card" style="margin-top:1.5rem">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:1rem">
        <div>
          <h2 style="margin:0">${s.label} <span style="color:var(--text-secondary);font-size:0.875rem;font-weight:400">(${items.length})</span></h2>
          <p style="color:var(--text-secondary);font-size:0.813rem;margin:2px 0 0">${s.desc}</p>
        </div>
      </div>`;

    items.forEach((p, i) => {
      const title = displayTitle(p);
      const abstract = (p.abstract || '').substring(0, 200) + ((p.abstract || '').length > 200 ? '...' : '');
      const arxivUrl = p.arxiv_id ? 'https://arxiv.org/abs/' + p.arxiv_id : '#';
      const pdfUrl = p.arxiv_id ? 'https://arxiv.org/pdf/' + p.arxiv_id : '#';

      html += `
        <div style="padding:12px 0;border-bottom:1px solid var(--border)">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px">
            <div style="flex:1">
              <a href="${arxivUrl}" target="_blank" style="color:var(--accent);text-decoration:none;font-weight:600;font-size:0.95rem">${escapeHtml(title)}</a>
              <p style="color:var(--text-secondary);font-size:0.813rem;margin:4px 0 0">${abstract}</p>
            </div>
            <button class="btn btn-success" onclick="quickGenerateUrl('${pdfUrl}', this)" style="font-size:0.75rem;padding:4px 10px;white-space:nowrap">🎙️</button>
          </div>
        </div>`;
    });

    html += '</div>';
  });

  html += `<script>
    async function quickGenerate(triggerBtn) {
      const url = document.getElementById('quick-gen-url').value.trim();
      if (!url) { showToast('Enter a URL', 'error'); return; }
      const ok = await quickGenerateUrl(url, triggerBtn || document.getElementById('quick-generate-btn'));
      if (ok) {
        document.getElementById('quick-gen-url').value = '';
      }
    }
    async function quickGenerateUrl(url, triggerBtn) {
      const btn = triggerBtn || null;
      const originalLabel = btn ? btn.innerHTML : null;
      if (btn) {
        btn.disabled = true;
        btn.innerHTML = '⏳';
      }
      try {
        const res = await fetch('/api/generate', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({urls: [url], action: 'generate'}),
          credentials: 'same-origin'
        });
        const data = await res.json();
        if (data.code === 'already_covered') showCoveredPapers(data);
        if (!data.success) {
          throw new Error(data.error || 'Failed to queue generation');
        }
        const duplicate = Boolean(data.duplicate);
        const state = data.existing_submission && data.existing_submission.status
          ? data.existing_submission.status.replace(/_/g, ' ')
          : 'existing submission';
        showToast(duplicate ? ('Already tracked — ' + state) : 'Queued for generation!');
        setTimeout(() => location.reload(), 350);
        return true;
      } catch(e) {
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = originalLabel || '🎙️';
        }
        showToast('Failed: ' + e.message, 'error');
        return false;
      }
    }
    async function retrySubmission(key) {
      try {
        const res = await fetch('/api/submissions/status', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ key, status: 'submitted' }),
          credentials: 'same-origin'
        });
        const data = await res.json();
        if (data.success) {
          showToast('Reset to submitted — awaiting generation pickup');
          setTimeout(() => location.reload(), 800);
        } else {
          showToast(data.error || 'Retry failed', 'error');
        }
      } catch(e) { showToast('Retry failed: ' + e.message, 'error'); }
    }
  </script>`;

  return html;
}


function queuePage() {
  return `
    <div class="page-header">
      <h1>Editorial Queue</h1>
      <p>Papers ranked by relevance score</p>
    </div>

    <div id="queue-container">
      <div class="loading">
        <div class="spinner"></div>
        Loading queue...
      </div>
    </div>

    <script>
      loadQueue();
    </script>
  `;
}


// Conference data - centralized for easy updates
const CONFERENCES = {
  'neurips2025': {
    id: 'neurips2025',
    name: 'NeurIPS 2025',
    fullName: 'Conference on Neural Information Processing Systems 2025',
    color: '#a371f7',
    badgeText: 'NeurIPS',
    episodes: [
      { id: 37, title: 'CARTRIDGE: Keys as Routers in KV Caches', date: '2025-01-15' },
      { id: 39, title: 'Tokenization Bias in Language Models', date: '2025-01-22' }
    ]
  },
  'icml2024': {
    id: 'icml2024',
    name: 'ICML 2024',
    fullName: 'International Conference on Machine Learning 2024',
    color: '#58a6ff',
    badgeText: 'ICML',
    episodes: [
      { id: 34, title: 'Structured State Space Duality', date: '2024-12-10' }
    ]
  },
  'iclr2026': {
    id: 'iclr2026',
    name: 'ICLR 2026',
    fullName: 'International Conference on Learning Representations 2026',
    color: '#3fb950',
    badgeText: 'ICLR',
    episodes: [
      { id: 46, title: 'Gradient Descent at Inference Time', date: '2026-02-28' }
    ]
  },
  'fast26': {
    id: 'fast26',
    name: "FAST '26",
    fullName: 'USENIX Conference on File and Storage Technologies 2026',
    color: '#c9302c',
    badgeText: 'USENIX',
    episodes: [],
    status: 'generating',
    papers: [
      { name: 'fast26-liu-yang', authors: 'Liu et al.', url: 'https://www.usenix.org/system/files/fast26-liu-yang.pdf' },
      { name: 'fast26-hu-shipeng', authors: 'Hu et al.', url: 'https://www.usenix.org/system/files/fast26-hu-shipeng.pdf' },
      { name: 'fast26-zheng', authors: 'Zheng et al.', url: 'https://www.usenix.org/system/files/fast26-zheng.pdf' },
      { name: 'fast26-liu-qingyuan', authors: 'Liu et al.', url: 'https://www.usenix.org/system/files/fast26-liu-qingyuan.pdf' },
      { name: 'fast26-an', authors: 'An et al.', url: 'https://www.usenix.org/system/files/fast26-an.pdf' },
      { name: 'fast26-liu-yubo', authors: 'Liu et al.', url: 'https://www.usenix.org/system/files/fast26-liu-yubo.pdf' }
    ]
  }
};

function conferencesPage() {
  const conferenceCards = Object.values(CONFERENCES).map(conf => `
    <a href="/conference/${conf.id}" class="conference-card" style="border-left: 4px solid ${conf.color};">
      <div class="conf-badge" style="background: ${conf.color};">${conf.badgeText}</div>
      <h3>${conf.name}</h3>
      <p>${conf.fullName}</p>
      <span class="conf-count" style="color: ${conf.color};">
        ${conf.episodes.length} episode${conf.episodes.length !== 1 ? 's' : ''}
        ${conf.status === 'generating' ? ' (generating)' : ''}
      </span>
    </a>
  `).join('');

  return `
    <div class="page-header">
      <h1>Conferences</h1>
      <p>Episodes organized by academic conference</p>
    </div>

    <div class="stats-grid" style="margin-bottom: 2rem;">
      <div class="stat-card">
        <div class="stat-value">${Object.keys(CONFERENCES).length}</div>
        <div class="stat-label">Tracked Conferences</div>
        <div class="stat-icon">🎓</div>
      </div>
      <div class="stat-card">
        <div class="stat-value">${Object.values(CONFERENCES).reduce((sum, c) => sum + c.episodes.length, 0)}</div>
        <div class="stat-label">Total Episodes</div>
        <div class="stat-icon">🎙️</div>
      </div>
      <div class="stat-card">
        <div class="stat-value">${Object.values(CONFERENCES).filter(c => c.status === 'generating').length}</div>
        <div class="stat-label">In Progress</div>
        <div class="stat-icon">⏳</div>
      </div>
    </div>

    <h2>All Conferences</h2>
    <div class="conference-grid">
      ${conferenceCards}
    </div>
  `;
}

function conferenceDetailPage(confId) {
  const conf = CONFERENCES[confId];
  if (!conf) {
    return `
      <div class="empty-state">
        <div class="empty-state-icon">🔍</div>
        <h3>Conference not found</h3>
        <p><a href="/conferences">Back to conferences</a></p>
      </div>
    `;
  }

  const episodeCards = conf.episodes.length > 0 ? conf.episodes.map(ep => `
    <div class="card" style="border-left: 4px solid ${conf.color};">
      <div class="card-header">
        <div>
          <div class="card-title">${ep.title}</div>
          <div class="card-subtitle">Episode ${ep.id} • ${ep.date}</div>
        </div>
      </div>
      <div class="draft-actions">
        <a href="${PODCAST_DOMAIN}/episodes/${ep.id}.html" target="_blank" class="btn btn-primary">
          ▶ Play Episode
        </a>
        <a href="${PODCAST_DOMAIN}/episodes/${ep.id}.mp3" target="_blank" class="btn btn-secondary">
          ⬇ Download MP3
        </a>
      </div>
    </div>
  `).join('') : `
    <div class="empty-state">
      <div class="empty-state-icon">📄</div>
      <h3>Episodes generating...</h3>
      <p>Conference paper podcasts are being generated. Check back soon.</p>
    </div>
  `;

  const papersSection = conf.papers ? `
    <div class="card" style="margin-top: 1.5rem;">
      <h2>Submitted Papers</h2>
      <table style="width:100%;font-size:0.875rem">
        <thead>
          <tr style="text-align:left;color:var(--text-secondary)">
            <th style="padding:8px 0">Paper</th>
            <th>Authors</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          ${conf.papers.map(p => `
            <tr>
              <td style="padding:6px 0"><a href="${p.url}" target="_blank">${p.name}</a></td>
              <td>${p.authors}</td>
              <td><span class="badge badge-warning">Generating</span></td>
            </tr>
          `).join('')}
        </tbody>
      </table>
    </div>
  ` : '';

  return `
    <div class="page-header">
      <h1 style="display:flex;align-items:center;gap:12px">
        <span style="background:${conf.color};color:white;padding:4px 12px;border-radius:6px;font-size:0.7em;font-weight:700;letter-spacing:1px">${conf.badgeText}</span>
        ${conf.name}
      </h1>
      <p>${conf.fullName}</p>
    </div>

    <div class="card">
      <div style="display:flex;gap:2rem;flex-wrap:wrap;margin-bottom:1.5rem">
        <div>
          <div style="font-size:2rem;font-weight:700;color:${conf.color}">${conf.episodes.length}</div>
          <div style="color:var(--text-secondary);font-size:0.813rem">Episodes</div>
        </div>
        ${conf.papers ? `
        <div>
          <div style="font-size:2rem;font-weight:700;color:var(--warning)">${conf.papers.length}</div>
          <div style="color:var(--text-secondary);font-size:0.813rem">Papers Submitted</div>
        </div>
        ` : ''}
      </div>
      <a href="/conferences" class="btn btn-secondary">← Back to Conferences</a>
    </div>

    <div class="card" style="margin-top:1.5rem">
      <h2>Conference Episodes</h2>
      ${episodeCards}
    </div>

    ${papersSection}
  `;
}

function conferenceFAST26Page() {
  return conferenceDetailPage('fast26');
}

// Statuses that belong on the Submit tab (pre-draft generation pipeline).
// Once a submission reaches draft_generated or beyond, it moves to the
// Drafts tab for review/publish tracking.
const SUBMIT_TAB_STATUSES = [
  'submitted', 'pending',
  'generation_claimed', 'generation_running',
  'generation_failed',
];

function submitPage(subsData) {
  const allSubmissions = (subsData && subsData.submissions) || [];
  // Only show pre-draft pipeline submissions on the Submit tab.
  const submissions = allSubmissions.filter(s =>
    SUBMIT_TAB_STATUSES.includes(s.status)
  );

  let recentHtml = '';
  if (submissions.length === 0) {
    recentHtml = '<div class="empty-state" style="padding:2rem 0"><p style="color:var(--text-secondary)">No submissions yet</p></div>';
  } else {
    recentHtml = submissions.map(sub => renderSubmissionRow(sub)).join('');
  }

  return `
    <div class="page-header">
      <h1>Submit Papers</h1>
      <p>Add paper URLs for podcast generation — include special instructions for how episodes should be produced</p>
    </div>

    <div class="card">
      <h2>New Submission</h2>
      <form id="submit-form" onsubmit="handleSubmit(event)">
        <div class="form-group" style="margin-top:1rem;padding:0.75rem;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;margin-bottom:1rem">
          <label style="display:flex;align-items:center;gap:0.5rem;cursor:pointer;margin:0">
            <input type="checkbox" id="custom-script-mode" style="cursor:pointer" onchange="toggleCustomScriptMode()" />
            <span>
              <strong>📝 Custom Script Mode</strong>
              <span style="display:block;color:var(--text-secondary);font-size:0.813rem;margin-top:2px">
                Generate from a complete script/transcript instead of analyzing papers.
                Ideal for special episodes, meta-commentary, or scripted content.
              </span>
            </span>
          </label>
        </div>

        <div id="paper-urls-section">
          <div class="form-group">
            <label for="urls">Paper URLs (one per line)</label>
            <textarea id="urls" placeholder="https://arxiv.org/abs/2401.12345
https://www.usenix.org/system/files/fast26-example.pdf
https://example.com/paper.pdf" rows="6"></textarea>
          </div>
          <div class="form-group" style="margin-top: 1rem;">
            <label for="pdf-upload">Or upload a PDF file (optional)</label>
            <input type="file" id="pdf-upload" accept="application/pdf" style="display:block;margin-top:0.25rem;color:var(--text-primary)" />
            <p style="color:var(--text-muted,#8b949e);font-size:0.75rem;margin-top:4px">
              Max 15 MB. The PDF is uploaded to R2 and its URL is added to the submission.
            </p>
          </div>
        </div>

        <div id="custom-script-section" style="display:none">
          <div class="form-group">
            <label for="script-content">Complete Script / Transcript</label>
            <textarea id="script-content" placeholder="Paste your full episode script or transcript here (can be 20,000+ characters).
The system will generate audio from this using two-host dialogue (Hal Turing and Dr. Ada Shannon)." rows="12" style="font-family:monospace;font-size:0.875rem"></textarea>
            <p style="color:var(--text-secondary);font-size:0.75rem;margin-top:4px">
              For verbatim reproduction, start with: THIS IS A COMPLETE, FINAL SCRIPT. Perform it AS WRITTEN.
            </p>
          </div>
        </div>

        <div class="form-group" style="margin-top: 1rem;">
          <label for="instructions">Special Instructions (optional)</label>
          <textarea id="instructions" placeholder="Example: These papers are from USENIX FAST'26. Use the prefix 'FAST26:' in the episode title. Cover them serially so later episodes can reference earlier ones by title. Create a conference page to track all FAST26 episodes together.

Other ideas:
• Group related papers into a series
• Request specific analysis angles
• Ask for cross-references to prior episodes
• Specify a conference or workshop theme" rows="6" style="font-size: 0.875rem;"></textarea>
          <p style="color:var(--text-secondary);font-size:0.75rem;margin-top:2px">In Custom Script Mode, instructions guide how the script is performed.</p>
        </div>
        <div class="form-group" style="margin-top:1rem;padding:0.75rem;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px">
          <label style="display:flex;align-items:flex-start;gap:0.5rem;cursor:pointer;margin:0">
            <input type="checkbox" id="private-submission" style="margin-top:4px" />
            <span>
              <strong style="color:var(--purple,#a371f7)">🔒 Private podcast</strong>
              <span style="display:block;color:var(--text-secondary);font-size:0.813rem;margin-top:2px">
                Generated draft will NOT appear on the public drafts page.
                Intended as an owner-only episode — stays under your private
                namespace. Use when the source material is personal or not
                ready for public review.
              </span>
            </span>
          </label>
        </div>
        <p style="color: var(--text-secondary); font-size: 0.813rem; margin-bottom: 1rem;">
          <strong>Accepts:</strong> arXiv PDFs, arXiv abstract pages, USENIX/ACM/IEEE paper PDFs, direct PDF URLs, HTML paper pages, or a local PDF file.<br>
          <strong>Instructions:</strong> Add context like conference names, series ordering, title prefixes, or analysis focus. Papers from the same submission are processed together.
        </p>
        <button type="submit" class="btn btn-primary">Submit Papers</button>
      </form>
    </div>

    <div class="card" style="margin-top: 1.5rem;">
      <h2>Conference Pages</h2>
      <p style="color: var(--text-secondary); margin-bottom: 1rem;">Track all episodes from a conference or event in one place.</p>
      <div class="conference-grid">
        <a href="/conference/fast26" class="conference-card">
          <div class="conf-badge">USENIX</div>
          <h3>FAST '26</h3>
          <p>File and Storage Technologies</p>
          <span class="conf-count" id="fast26-count">0 episodes</span>
        </a>
      </div>
    </div>

    <div class="card" style="margin-top: 1.5rem;">
      <h2>Recent Submissions</h2>
      <div id="submissions-container">${recentHtml}</div>
    </div>
  `;
}


function issuesPageWithData(data) {
  const issues = data.issues || [];
  if (issues.length === 0) {
    return `<div class="page-header"><h1>Community Issues</h1><p>Issues from <a href="https://github.com/mcgrof/ai-post-transformers/issues" target="_blank">GitHub</a></p></div>
    <div class="card"><div class="empty-state"><div class="empty-state-icon">📝</div><h3>No open issues</h3><p><a href="https://github.com/mcgrof/ai-post-transformers/issues/new" target="_blank">Create one on GitHub</a></p></div></div>`;
  }

  const cards = issues.map(i => `
    <div class="card" style="margin-bottom:1rem">
      <div style="display:flex;justify-content:space-between;align-items:flex-start">
        <div>
          <h3 style="margin:0 0 4px"><a href="${i.html_url}" target="_blank" style="color:var(--accent);text-decoration:none">#${i.number} ${i.title}</a></h3>
          <div style="color:var(--text-secondary);font-size:0.813rem">
            by ${i.user?.login || 'unknown'} · ${new Date(i.created_at).toLocaleDateString()}
            ${i.comments > 0 ? ' · 💬 ' + i.comments : ''}
          </div>
        </div>
        <div style="display:flex;gap:4px">${(i.labels || []).map(l => '<span class="badge" style="background:' + (l.color ? '#' + l.color + '33' : 'var(--surface)') + ';color:' + (l.color ? '#' + l.color : 'var(--text)') + ';font-size:0.7rem;padding:2px 6px;border-radius:4px">' + l.name + '</span>').join('')}</div>
      </div>
      ${i.body ? '<p style="color:var(--text-secondary);font-size:0.875rem;margin:0.5rem 0 0">' + (i.body.substring(0, 200) + (i.body.length > 200 ? '...' : '')) + '</p>' : ''}
    </div>
  `).join('');

  return `<div class="page-header"><h1>Community Issues</h1><p>${issues.length} open issues from <a href="https://github.com/mcgrof/ai-post-transformers/issues" target="_blank">GitHub</a></p></div>${cards}`;
}

function issuesPage() {
  return `
    <div class="page-header">
      <h1>Community Issues</h1>
      <p>GitHub issues and feature requests</p>
    </div>

    <div id="issues-container">
      <div class="loading">
        <div class="spinner"></div>
        Loading issues...
      </div>
    </div>

    <script>
      loadIssues();
    </script>
  `;
}

function automationPage(data) {
  const { adminEmail, adminId, service, timer, envFile, installCommands } = data;
  const esc = escapeHtml;
  return `
    <div class="page-header">
      <h1>Automation / Systemd</h1>
      <p>Podcast worker systemd units for <strong>${esc(adminEmail || adminId)}</strong></p>
      <p style="color:var(--text-secondary);font-size:0.813rem;margin-top:4px">
        The worker runs two phases each tick: (1) pick up pending submissions and generate drafts, (2) claim and process approved publish jobs.
      </p>
    </div>

    <div class="card" style="margin-bottom:1rem">
      <h3 style="margin:0 0 0.5rem">Service Unit</h3>
      <p style="color:var(--text-secondary);font-size:0.813rem;margin-bottom:0.5rem">
        Install as <code>~/.config/systemd/user/podcast-worker.service</code>
      </p>
      <pre style="background:var(--bg-tertiary);padding:1rem;border-radius:6px;overflow-x:auto;font-size:0.813rem;line-height:1.5"><code>${esc(service)}</code></pre>
    </div>

    <div class="card" style="margin-bottom:1rem">
      <h3 style="margin:0 0 0.5rem">Timer Unit</h3>
      <p style="color:var(--text-secondary);font-size:0.813rem;margin-bottom:0.5rem">
        Install as <code>~/.config/systemd/user/podcast-worker.timer</code>
      </p>
      <pre style="background:var(--bg-tertiary);padding:1rem;border-radius:6px;overflow-x:auto;font-size:0.813rem;line-height:1.5"><code>${esc(timer)}</code></pre>
    </div>

    <div class="card" style="margin-bottom:1rem">
      <h3 style="margin:0 0 0.5rem">Environment File</h3>
      <p style="color:var(--text-secondary);font-size:0.813rem;margin-bottom:0.5rem">
        Install as <code>~/.config/podcast-worker/env</code> — fill in credentials
      </p>
      <pre style="background:var(--bg-tertiary);padding:1rem;border-radius:6px;overflow-x:auto;font-size:0.813rem;line-height:1.5"><code>${esc(envFile)}</code></pre>
    </div>

    <div class="card" style="margin-bottom:1rem">
      <h3 style="margin:0 0 0.5rem">Install Commands</h3>
      <pre style="background:var(--bg-tertiary);padding:1rem;border-radius:6px;overflow-x:auto;font-size:0.813rem;line-height:1.5"><code>${esc(installCommands)}</code></pre>
    </div>
  `;
}

// ============================================================================
// CLIENT-SIDE JAVASCRIPT
// ============================================================================
const clientScript = `
let rejectingDraftKey = null;

// Audio seek helper
function seekAudio(btn, delta) {
  var a = btn.closest('.card, .draft-item').querySelector('audio');
  if (!a) return;
  var t = a.currentTime + delta;
  if (t < 0) t = 0;
  if (a.duration && isFinite(a.duration) && t > a.duration) t = a.duration;
  a.currentTime = t;
}

async function deletePrivatePodcastUI(key) {
  if (!confirm('Delete this private podcast? This cannot be undone.')) return;
  try {
    const res = await adminApiFetch('/api/private-podcasts', {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key }),
    });
    const data = await res.json();
    if (data.success) {
      showToast('Private podcast deleted');
      window.location.reload();
    } else {
      showToast(data.error || 'Failed to delete', 'error');
    }
  } catch (err) {
    if (err.message === 'ACCESS_SESSION_EXPIRED') {
      showToast('Session expired — reloading...', 'error');
      setTimeout(function() { window.location.reload(); }, 1500);
      return;
    }
    showToast('Failed to delete: ' + err.message, 'error');
  }
}

// Toast notifications
function showToast(message, type = 'success') {
  const container = document.getElementById('toast-container');
  const toast = document.createElement('div');
  toast.className = 'toast toast-' + type;
  toast.innerHTML = '<span>' + (type === 'success' ? '✓' : '✕') + '</span><span>' + message + '</span>';
  container.appendChild(toast);
  setTimeout(() => toast.remove(), 4000);
}

async function copyReleaseTag(event) {
  if (event) {
    event.preventDefault();
    event.stopPropagation();
  }
  const button = event && event.currentTarget ? event.currentTarget : null;
  const tag = button && button.dataset ? button.dataset.release : '${ADMIN_RELEASE_TAG}';

  async function tryNavigatorClipboard() {
    if (!navigator.clipboard || !navigator.clipboard.writeText) return false;
    await navigator.clipboard.writeText(tag);
    return true;
  }

  function tryExecCommand() {
    const textarea = document.createElement('textarea');
    textarea.value = tag;
    textarea.setAttribute('readonly', '');
    textarea.style.position = 'fixed';
    textarea.style.top = '-1000px';
    textarea.style.left = '-1000px';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    textarea.setSelectionRange(0, textarea.value.length);
    let ok = false;
    try {
      ok = document.execCommand('copy');
    } catch (err) {
      ok = false;
    }
    textarea.remove();
    return ok;
  }

  function flashCopied() {
    if (!button) return;
    const previous = button.innerHTML;
    button.innerHTML = '<span aria-hidden="true">✅</span><span>Copied!</span>';
    setTimeout(() => {
      button.innerHTML = previous;
    }, 1200);
  }

  try {
    let copied = false;
    try {
      copied = await tryNavigatorClipboard();
    } catch (err) {
      copied = false;
    }
    if (!copied) {
      copied = tryExecCommand();
    }
    if (copied) {
      flashCopied();
      showToast('Copied release tag: ' + tag);
      return;
    }

    window.prompt('Copy release tag:', tag);
    showToast('Clipboard blocked — release tag shown for manual copy', 'error');
  } catch (err) {
    window.prompt('Copy release tag:', tag);
    showToast('Clipboard blocked — release tag shown for manual copy', 'error');
  }
}

// Drafts
function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function splitDraftSources(text) {
  const raw = String(text || '');
  const match = raw.match(/(?:\\n\\s*Sources:\\s*\\n?|Sources:\\s*)/i);
  if (!match) {
    return { body: raw.trim(), sources: '' };
  }
  const idx = match.index || 0;
  return {
    body: raw.slice(0, idx).trim(),
    sources: raw.slice(idx + match[0].length).trim(),
  };
}

function formatDraftSourcesHtml(sourcesRaw, preview = false) {
  if (!sourcesRaw) return '';
  let body = String(sourcesRaw || '');
  body = body.replace(/(\d+\.\s)/g, '\\n$1');
  body = body.replace(/(https?:\\/\\/)/g, '\\n$1');
  body = body.replace(/[ 	]+/g, ' ');
  body = body.replace(/\\n\\s*/g, '\\n').trim();

  const lines = body.split(/\\n+/).map(line => line.trim()).filter(Boolean);
  const rendered = [];
  let pendingTitle = null;
  let sourceCount = 0;

  function flushTitle() {
    if (pendingTitle) {
      rendered.push(escapeHtml(pendingTitle.trim()));
      pendingTitle = null;
      sourceCount += 1;
    }
  }

  for (const line of lines) {
    if (/^https?:\\/\\//i.test(line)) {
      flushTitle();
      const urls = line.match(/https?:\\/\\/[^\\s,)]+/g) || [];
      for (const url of urls) {
        const esc = escapeHtml(url);
        rendered.push('<a href="' + esc + '" target="_blank" rel="noopener noreferrer">' + esc + '</a>');
      }
      if (urls.length > 1) sourceCount += urls.length - 1;
      continue;
    }
    if (/^\d+\.\s/.test(line)) {
      flushTitle();
      pendingTitle = line;
      continue;
    }
    if (pendingTitle) pendingTitle += ' ' + line;
    else {
      rendered.push(escapeHtml(line));
      sourceCount += 1;
    }
  }
  flushTitle();

  const visible = preview ? rendered.slice(0, 4) : rendered;
  const label = preview && sourceCount > 0 ? 'Sources (' + sourceCount + ')' : 'Sources:';
  return '<div class="card-sources"><strong>' + label + '</strong><br><br>' + visible.join('<br>') + '</div>';
}

function formatDraftDescription(desc, preview = false) {
  const text = String(desc || 'No description available');
  const parts = splitDraftSources(text);
  const bodyText = preview && parts.body.length > 220 ? parts.body.slice(0, 220).trimEnd() + '...' : parts.body;

  let html = escapeHtml(bodyText).replace(/\\n/g, '<br>');
  html = html.replace(/(<br>\\s*){3,}/g, '<br><br>');
  if (parts.sources) {
    html += formatDraftSourcesHtml(parts.sources, preview);
  }
  return html;
}

function toggleDraftDescription(btn) {
  const wrap = btn.closest('.draft-description, .draft-desc-wrap');
  if (!wrap) return;
  const preview = wrap.querySelector('.desc-preview');
  const full = wrap.querySelector('.desc-full');
  const showingFull = full && full.style.display !== 'none';
  if (preview) preview.style.display = showingFull ? 'block' : 'none';
  if (full) full.style.display = showingFull ? 'none' : 'block';
  btn.textContent = showingFull ? 'Show more' : 'Show less';
}

async function loadDrafts() {
  // Skip if server-rendered content already present
  const dc = document.getElementById("drafts-container");
  if (!dc || !dc.querySelector(".loading")) return;

  const container = document.getElementById('drafts-container');
  try {
    const res = await fetch('/api/drafts', {credentials: 'same-origin'});
    const data = await res.json();

    if (!data.drafts || data.drafts.length === 0) {
      container.innerHTML = '<div class="empty-state"><div class="empty-state-icon">🎧</div><h3>No pending drafts</h3><p>All caught up! No drafts waiting for review.</p></div>';
      return;
    }

    container.innerHTML = '<div class="draft-list">' + data.drafts.map(function(draft) {
      return '<div class="draft-item" data-key="' + draft.key + '">'
        + '<div class="draft-header"><div><div class="draft-title">' + (draft.title || 'Untitled') + '</div>'
        + '<div class="draft-meta"><span>📅 ' + (draft.date || 'Unknown date') + '</span><span>⏱️ ' + (draft.duration || 'Unknown duration') + '</span>'
        + (function(dr){var s=dr.key||dr.draft_stem||dr.draft_key||dr.basename||'';var mm=String(s).match(/-([0-9a-f]{6})(?:\.[a-z0-9]+)?$/i);var p=[];var id=dr.episodeId!=null?dr.episodeId:(dr.id!=null?dr.id:null);if(id!==null&&id!=='')p.push('ID '+id);if(mm)p.push(mm[1]);return p.length?'<span style="font-family:monospace;font-size:0.7rem;color:var(--text-secondary);background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:4px;padding:1px 6px;margin-left:6px" title="admin-only draft id / version hash">'+p.join(' · ')+'</span>':'';})(draft)
        + '</div>'
        + '</div></div>'
        + '<div class="draft-description" style="line-height:1.55">'
        + '<div class="desc-preview">' + formatDraftDescription(draft.description || 'No description available', true) + '</div>'
        + (((draft.description || 'No description available').length > 220)
            ? ('<div class="desc-full" style="display:none">' + formatDraftDescription(draft.description || 'No description available', false) + '</div>'
               + '<button type="button" onclick="toggleDraftDescription(this)" style="background:none;border:none;color:var(--accent);cursor:pointer;padding:0;font-size:0.8rem;margin-top:0.5rem">Show more</button>')
            : '')
        + '</div>'
        + '<div style="display:flex;align-items:center;gap:4px;margin:0.75rem 0">'
        + '<button onclick="seekAudio(this,-60)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Rewind 1 min">⏪1m</button>'
        + '<button onclick="seekAudio(this,-15)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Rewind 15s">⏪15s</button>'
        + '<audio controls preload="none" style="flex:1;height:40px"><source src="' + draft.audioUrl + '" type="audio/mpeg"></audio>'
        + '<button onclick="seekAudio(this,15)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Forward 15s">15s⏩</button>'
        + '<button onclick="seekAudio(this,60)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Forward 1 min">1m⏩</button>'
        + '</div>'
        + '<div class="draft-actions">'
        + renderDraftActionButtons(draft)
        + '</div>'
        + '</div>';
    }).join('') + '</div>';
  } catch (err) {
    container.innerHTML = '<div class="empty-state"><div class="empty-state-icon">⚠️</div><h3>Failed to load drafts</h3><p>' + err.message + '</p></div>';
  }
}

async function adminApiFetch(path, options) {
  const res = await fetch(path, {
    credentials: 'same-origin',
    redirect: 'manual',
    ...options,
  });
  if (res.type === 'opaqueredirect' || res.status === 0 || res.status === 302) {
    throw new Error('ACCESS_SESSION_EXPIRED');
  }
  const ct = (res.headers.get('content-type') || '');
  if (!ct.includes('application/json')) {
    throw new Error('ACCESS_SESSION_EXPIRED');
  }
  return res;
}

async function approveDraft(key) {
  try {
    const res = await adminApiFetch('/api/review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key, action: 'approve' })
    });
    const data = await res.json();
    if (data.success) {
      showToast('Draft approved successfully');
      window.location.reload();
    } else {
      showToast(data.error || 'Failed to approve draft', 'error');
    }
  } catch (err) {
    if (err.message === 'ACCESS_SESSION_EXPIRED') {
      showToast('Session expired — reloading to re-authenticate...', 'error');
      setTimeout(function() { window.location.reload(); }, 1500);
      return;
    }
    showToast('Failed to approve draft: ' + err.message, 'error');
  }
}

async function moveDraftToPrivate(key) {
  if (!confirm('Move this draft to your private podcasts? It will be removed from the public drafts page and only visible to you.')) {
    return;
  }
  try {
    const res = await adminApiFetch('/api/review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key, action: 'save_private' })
    });
    const data = await res.json();
    if (data.success) {
      showToast('Moved to private podcasts');
      window.location.reload();
    } else {
      showToast(data.error || 'Failed to move to private', 'error');
    }
  } catch (err) {
    if (err.message === 'ACCESS_SESSION_EXPIRED') {
      showToast('Session expired — reloading to re-authenticate...', 'error');
      setTimeout(function() { window.location.reload(); }, 1500);
      return;
    }
    showToast('Failed to move to private: ' + err.message, 'error');
  }
}

function openRejectModal(key) {
  rejectingDraftKey = key;
  document.getElementById('reject-modal').style.display = 'flex';
  document.getElementById('reject-reason').value = '';
}

function closeRejectModal() {
  rejectingDraftKey = null;
  document.getElementById('reject-modal').style.display = 'none';
}

async function confirmReject() {
  const reason = document.getElementById('reject-reason').value.trim();
  if (!reason) {
    showToast('Please provide a reason for rejection', 'error');
    return;
  }
  try {
    const res = await adminApiFetch('/api/review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: rejectingDraftKey, action: 'reject', reason })
    });
    const data = await res.json();
    if (data.success) {
      showToast('Draft rejected');
      closeRejectModal();
      window.location.reload();
    } else {
      showToast(data.error || 'Failed to reject draft', 'error');
    }
  } catch (err) {
    if (err.message === 'ACCESS_SESSION_EXPIRED') {
      showToast('Session expired — reloading to re-authenticate...', 'error');
      setTimeout(function() { window.location.reload(); }, 1500);
      return;
    }
    showToast('Failed to reject draft: ' + err.message, 'error');
  }
}

// --- Edit Draft ---
let editingDraftKey = null;

async function openEditModal(key) {
  editingDraftKey = key;
  document.getElementById('edit-title').value = '';
  document.getElementById('edit-description').value = '';
  document.getElementById('edit-modal').style.display = 'flex';
  // Load current metadata from API to avoid embedding raw text in HTML
  try {
    const res = await adminApiFetch('/api/drafts');
    const data = await res.json();
    const all = [...(data.drafts || []), ...(data.all_drafts || [])];
    const match = all.find(function(d) { return d.key === key; });
    if (match) {
      document.getElementById('edit-title').value = match.title || '';
      document.getElementById('edit-description').value = match.description || '';
    }
  } catch (_) {
    // Pre-fill failed — user can still type values manually
  }
}

function closeEditModal() {
  editingDraftKey = null;
  document.getElementById('edit-modal').style.display = 'none';
}

async function confirmEditDraft() {
  const title = document.getElementById('edit-title').value.trim();
  const description = document.getElementById('edit-description').value.trim();
  if (!title && !description) {
    showToast('Please provide a title or description', 'error');
    return;
  }
  try {
    const payload = { key: editingDraftKey, action: 'edit_draft' };
    if (title) payload.title = title;
    if (description) payload.description = description;
    const res = await adminApiFetch('/api/review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (data.success) {
      showToast('Draft updated');
      closeEditModal();
      window.location.reload();
    } else {
      showToast(data.error || 'Failed to update draft', 'error');
    }
  } catch (err) {
    if (err.message === 'ACCESS_SESSION_EXPIRED') {
      showToast('Session expired — reloading...', 'error');
      setTimeout(function() { window.location.reload(); }, 1500);
      return;
    }
    showToast('Failed to update draft: ' + err.message, 'error');
  }
}

// --- Regenerate New Version ---
let regeneratingDraftKey = null;
let regeneratingEpisodeKey = null;

function openRegenerateModal(key, episodeKey) {
  regeneratingDraftKey = key;
  regeneratingEpisodeKey = episodeKey;
  document.getElementById('regenerate-focus').value = '';
  const refField = document.getElementById('regenerate-reference-episodes');
  if (refField) refField.value = '';
  document.getElementById('regenerate-modal').style.display = 'flex';
}

function closeRegenerateModal() {
  regeneratingDraftKey = null;
  regeneratingEpisodeKey = null;
  document.getElementById('regenerate-modal').style.display = 'none';
}

async function confirmRegenerate() {
  try {
    const focusText = document.getElementById('regenerate-focus').value.trim();
    const refField = document.getElementById('regenerate-reference-episodes');
    const referenceEpisodes = refField
      ? refField.value.split('\\n').map(function(l) { return l.trim(); })
          .filter(function(l) { return l.length > 0; })
      : [];
    const res = await adminApiFetch('/api/review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        key: regeneratingDraftKey,
        action: 'regenerate_version',
        focus_text: focusText,
        reference_episodes: referenceEpisodes,
      })
    });
    const data = await res.json();
    if (data.success) {
      showToast('New version submitted for generation (v' + data.new_revision + ')');
      closeRegenerateModal();
      window.location.reload();
    } else {
      showToast(data.error || 'Failed to create new version', 'error');
    }
  } catch (err) {
    if (err.message === 'ACCESS_SESSION_EXPIRED') {
      showToast('Session expired — reloading...', 'error');
      setTimeout(function() { window.location.reload(); }, 1500);
      return;
    }
    showToast('Failed to create new version: ' + err.message, 'error');
  }
}

// --- Version History ---
function showVersionHistory(episodeKey) {
  document.getElementById('versions-modal').style.display = 'flex';
  document.getElementById('versions-container').innerHTML = '<div class="loading"><div class="spinner"></div> Loading versions...</div>';
  loadVersionHistory(episodeKey);
}

function closeVersionsModal() {
  document.getElementById('versions-modal').style.display = 'none';
}

async function loadVersionHistory(episodeKey) {
  try {
    const res = await adminApiFetch('/api/revisions?episode_key=' + encodeURIComponent(episodeKey));
    const data = await res.json();
    const container = document.getElementById('versions-container');
    if (!data.revisions || data.revisions.length === 0) {
      container.innerHTML = '<p style="color:var(--text-secondary);padding:1rem">No version history found.</p>';
      return;
    }
    container.innerHTML = data.revisions.map(function(rev) {
      const stateLabel = rev.revision_state || 'active';
      const stateBadge = stateLabel === 'published' ? 'badge-success'
        : stateLabel === 'rejected' ? 'badge-danger'
        : stateLabel === 'superseded' ? 'badge-warning'
        : 'badge-blue';
      const vis = rev.visibility === 'private' ? ' <span style="color:var(--purple);font-size:0.7rem">🔒 Private</span>' : '';
      return '<div class="card" style="margin-bottom:0.75rem;padding:0.75rem">'
        + '<div style="display:flex;justify-content:space-between;align-items:center">'
        + '<div><strong>v' + (rev.revision || '?') + '</strong> — ' + (rev.title || 'Untitled') + vis + '</div>'
        + '<span class="badge ' + stateBadge + '">' + stateLabel + '</span>'
        + '</div>'
        + '<div style="font-size:0.8rem;color:var(--text-secondary);margin-top:0.25rem">'
        + '📅 ' + (rev.date || 'Unknown') + ' · ⏱️ ' + (rev.duration || 'Unknown')
        + '</div>'
        + (rev.audioUrl ? '<audio controls preload="none" style="width:100%;height:32px;margin-top:0.5rem"><source src="' + rev.audioUrl + '" type="audio/mpeg"></audio>' : '')
        + '</div>';
    }).join('');
  } catch (err) {
    document.getElementById('versions-container').innerHTML = '<p style="color:var(--danger);padding:1rem">Failed to load versions: ' + err.message + '</p>';
  }
}

// Queue
async function loadQueue() {
  // Skip if server-rendered content already present
  const qc = document.getElementById("queue-container");
  if (!qc || !qc.querySelector(".loading")) return;

  const container = document.getElementById('queue-container');
  try {
    const res = await fetch('/api/queue', {credentials: 'same-origin'});
    const data = await res.json();

    if (!data.papers || data.papers.length === 0) {
      container.innerHTML = '<div class="empty-state"><div class="empty-state-icon">📚</div><h3>Queue is empty</h3><p>No papers in the editorial queue.</p></div>';
      return;
    }

    container.innerHTML = '<div class="queue-list">' + data.papers.map((paper, i) => \`
      <div class="queue-item" onclick="toggleQueueItem(this)">
        <div class="queue-item-header">
          <div class="queue-item-main">
            <div class="queue-item-title">
              <span>\${i + 1}.</span>
              \${paper.title}
            </div>
            <div class="badges">
              \${(paper.taxonomy || []).map(t => '<span class="badge badge-purple">' + t + '</span>').join('')}
              \${(paper.badges || []).map(b => '<span class="badge badge-blue">' + b + '</span>').join('')}
            </div>
            <div class="queue-item-source">\${paper.source || 'Unknown source'}</div>
          </div>
          <div class="queue-item-score">\${paper.score || 0}</div>
          <span class="expand-icon">▼</span>
        </div>
        <div class="queue-item-body">
          <p class="queue-item-abstract">\${paper.abstract || 'No abstract available.'}</p>
          \${paper.scoring ? \`
            <div class="score-breakdown">
              \${Object.entries(paper.scoring).map(([k, v]) => \`
                <div class="score-item">
                  <div class="score-item-label">\${k}</div>
                  <div class="score-item-value">\${v}</div>
                </div>
              \`).join('')}
            </div>
          \` : ''}
          <button class="btn btn-primary" onclick="event.stopPropagation(); generatePodcast('\${paper.id}')">
            🎙️ Generate Podcast
          </button>
        </div>
      </div>
    \`).join('') + '</div>';
  } catch (err) {
    container.innerHTML = '<div class="empty-state"><div class="empty-state-icon">⚠️</div><h3>Failed to load queue</h3><p>' + err.message + '</p></div>';
  }
}

function toggleQueueItem(el) {
  el.classList.toggle('expanded');
}

async function generatePodcast(paperId) {
  try {
    const res = await fetch('/api/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paperId })
    });
    const data = await res.json();
    if (data.success) {
      showToast('Podcast generation queued');
    } else {
      showToast(data.error || 'Failed to queue generation', 'error');
    }
  } catch (err) {
    showToast('Failed to queue generation: ' + err.message, 'error');
  }
}

// Submissions
async function loadSubmissions() {
  const container = document.getElementById('submissions-container');
  if (!container) return;
  try {
    const res = await fetch('/api/submissions');
    const data = await res.json();

    if (!data.submissions || data.submissions.length === 0) {
      container.innerHTML = '<div class="empty-state" style="padding: 2rem 0;"><p style="color: var(--text-secondary);">No submissions yet</p></div>';
      return;
    }

    container.innerHTML = data.submissions.map(sub => {
      const statusColors = {submitted:'#58a6ff',pending:'#58a6ff',generation_claimed:'#d29922',generation_running:'#d29922',draft_generated:'#3fb950',generation_failed:'#f85149',approved_for_publish:'#a371f7',published:'#3fb950',rejected:'#f85149'};
      const statusLabels = {submitted:'Submitted',pending:'Submitted',generation_claimed:'Claimed',generation_running:'Generating',draft_generated:'Draft Ready',generation_failed:'Failed',approved_for_publish:'Approved',published:'Published',rejected:'Rejected'};
      const st = sub.status || 'submitted';
      const c = statusColors[st] || '#8b949e';
      const l = statusLabels[st] || st;
      const meta = sub.metadata || {};
      let urlsHtml = '';
      (sub.urls || [sub.url]).forEach(u => {
        const m = meta[u];
        const short = u.length > 80 ? u.substring(0, 77) + '...' : u;
        if (m && m.enrichment_status === 'done' && m.title) {
          urlsHtml += '<div style="margin-bottom:4px"><a href="' + escapeHtml(u) + '" target="_blank" style="color:var(--accent,#58a6ff);text-decoration:none;font-size:0.875rem"><strong>' + escapeHtml(m.title) + '</strong></a>';
          const parts = [];
          if (m.published) parts.push(m.published.substring(0, 10));
          if (m.arxiv_id) parts.push('arXiv:' + m.arxiv_id);
          if (parts.length) urlsHtml += '<div style="font-size:0.7rem;color:var(--text-muted,#8b949e)">' + escapeHtml(parts.join(' \\u00b7 ')) + '</div>';
          if (m.summary) {
            const snip = m.summary.length > 180 ? m.summary.substring(0, 177) + '...' : m.summary;
            urlsHtml += '<div style="font-size:0.75rem;color:var(--text-secondary,#8b949e);margin-top:1px">' + escapeHtml(snip) + '</div>';
          }
          urlsHtml += '</div>';
        } else if (m && m.enrichment_status === 'pending') {
          urlsHtml += '<div style="margin-bottom:4px"><div style="font-size:0.875rem">' + escapeHtml(short) + '</div><div style="font-size:0.7rem;color:var(--text-muted,#8b949e);font-style:italic">\\u23f3 Enriching metadata\\u2026</div></div>';
        } else {
          urlsHtml += '<div style="font-size:0.875rem;margin-bottom:4px">' + escapeHtml(short) + '</div>';
        }
      });
      const claimedLine = sub.claimed_by
        ? '<div style="font-size:0.75rem;color:var(--text-secondary);margin-top:2px">Assigned to: ' + escapeHtml(sub.claimed_by) + '</div>'
        : '';
      const instrLine = sub.instructions
        ? '<div style="font-size:0.75rem;color:var(--text-secondary);margin-top:2px;font-style:italic">' + escapeHtml(sub.instructions.substring(0, 120)) + (sub.instructions.length > 120 ? '...' : '') + '</div>'
        : '';
      const errorLine = sub.error
        ? '<div style="font-size:0.75rem;color:#f85149;margin-top:2px">Error: ' + escapeHtml(sub.error) + '</div>'
        : '';
      return \`<div class="submission-item" style="display:flex;justify-content:space-between;align-items:flex-start;padding:8px 0;border-bottom:1px solid var(--border-color,#30363d)">
        <div style="flex:1">\${urlsHtml}\${instrLine}\${claimedLine}\${errorLine}<div style="font-size:0.75rem;color:var(--text-secondary);margin-top:2px">\${new Date(sub.timestamp).toLocaleString()}</div></div>
        <span style="padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:600;background:\${c}22;color:\${c};white-space:nowrap;margin-left:12px">\${l}</span>
      </div>\`;
    }).join('');
  } catch (err) {
    // Don't wipe server-rendered content on fetch failure (e.g. CF Access redirect).
    // Show a toast so the operator knows the refresh failed, but keep stale content visible.
    if (typeof showToast === 'function') {
      showToast('Could not refresh submissions list', 'error');
    }
  }
}

function toggleCustomScriptMode() {
  const isCustom = document.getElementById('custom-script-mode').checked;
  document.getElementById('paper-urls-section').style.display = isCustom ? 'none' : 'block';
  document.getElementById('custom-script-section').style.display = isCustom ? 'block' : 'none';
  document.querySelector('button[type="submit"]').textContent = isCustom ? 'Submit Script' : 'Submit Papers';
}

function showCoveredPapers(data) {
  let box = document.getElementById('covered-papers-notice');
  if (!box) {
    box = document.createElement('div');
    box.id = 'covered-papers-notice';
    box.setAttribute('role', 'alert');
    box.style.cssText = 'padding:14px;margin:12px 0;border:1px solid var(--accent);border-radius:8px';
    const target = document.getElementById('submit-form') || document.querySelector('.page-header');
    if (target) target.appendChild(box);
  }
  box.replaceChildren();
  const label = document.createElement('p');
  label.textContent = 'Already covered. Open the published episode:';
  box.appendChild(label);
  const seen = new Set();
  for (const episode of data.covered_episodes || []) {
    try {
      const url = new URL(episode.url);
      if (url.origin !== 'https://podcast.do-not-panic.com' || !url.pathname.startsWith('/episodes/') || seen.has(url.href)) continue;
      seen.add(url.href);
      const link = document.createElement('a');
      link.href = url.href;
      link.textContent = episode.title;
      link.style.display = 'block';
      box.appendChild(link);
    } catch {}
  }
}

async function handleSubmit(e) {
  e.preventDefault();
  const urlsField = document.getElementById('urls');
  const instrField = document.getElementById('instructions');
  const scriptField = document.getElementById('script-content');
  const customScriptCheckbox = document.getElementById('custom-script-mode');
  const pdfField = document.getElementById('pdf-upload');
  const privateCheckbox = document.getElementById('private-submission');
  const submitBtn = e.target.querySelector('button[type="submit"]');
  const isCustomScript = customScriptCheckbox && customScriptCheckbox.checked;
  const isPrivate = !!(privateCheckbox && privateCheckbox.checked);

  let urls, pdfFile;

  if (isCustomScript) {
    // Custom script mode
    const script = scriptField.value.trim();
    if (!script) {
      showToast('Please paste your script or transcript', 'error');
      return;
    }
    // Use a placeholder URL; the fallback_source_text will override it
    urls = ['https://internal.do-not-panic.com/custom-script'];
    pdfFile = null;
  } else {
    // Normal paper mode
    urls = urlsField.value.trim().split('\\n').filter(u => u.trim());
    pdfFile = pdfField && pdfField.files && pdfField.files[0] ? pdfField.files[0] : null;
    if (urls.length === 0 && !pdfFile) {
      showToast('Please enter at least one URL or pick a PDF file', 'error');
      return;
    }
  }

  // Basic URL validation
  const validUrlPattern = /^https?:\\/\\/.+/;
  const invalidUrls = urls.filter(u => !validUrlPattern.test(u.trim()));
  if (invalidUrls.length > 0) {
    showToast('Invalid URL format detected', 'error');
    return;
  }

  // PDF size cap — keep well under the Worker 100MB request limit
  // with headroom for base64 overhead.
  if (pdfFile && pdfFile.size > 15 * 1024 * 1024) {
    showToast('PDF is too large (max 15 MB)', 'error');
    return;
  }

  // Disable button and show progress
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = 'Submitting...';
  }

  try {
    const cleanUrls = urls.map(u => u.trim());

    // If the user picked a PDF, upload it first and append its public
    // URL to the list. The pdf endpoint returns { url: '...' }.
    if (pdfFile) {
      if (submitBtn) submitBtn.textContent = 'Uploading PDF...';
      const buf = await pdfFile.arrayBuffer();
      // Convert ArrayBuffer -> base64 without blowing the stack on
      // large files.
      let b64 = '';
      const bytes = new Uint8Array(buf);
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {
        b64 += String.fromCharCode.apply(
          null, bytes.subarray(i, i + chunk));
      }
      b64 = btoa(b64);
      const uploadRes = await fetch('/api/upload-pdf', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filename: pdfFile.name, data_b64: b64 }),
      });
      if (!uploadRes.ok) {
        let msg = 'PDF upload failed (' + uploadRes.status + ')';
        try { const d = await uploadRes.json(); if (d.error) msg = d.error; } catch (_) {}
        showToast(msg, 'error');
        return;
      }
      const uploadData = await uploadRes.json();
      if (!uploadData.url) {
        showToast('PDF upload returned no URL', 'error');
        return;
      }
      cleanUrls.push(uploadData.url);
      if (submitBtn) submitBtn.textContent = 'Submitting...';
    }

    const instrText = instrField.value.trim() || null;

    // Build submission payload
    const submitPayload = {
      urls: cleanUrls,
      instructions: instrText,
      visibility: isPrivate ? 'private' : 'public',
    };

    // For custom script mode, add metadata with fallback_source_text
    if (isCustomScript) {
      const script = scriptField.value.trim();
      submitPayload.metadata = {
        'https://internal.do-not-panic.com/custom-script': {
          fallback_source_text: script,
          title: 'Custom Script Episode',
        }
      };
    }

    const res = await fetch('/api/submit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(submitPayload)
    });
    if (!res.ok) {
      let msg = 'Server error (' + res.status + ')';
      try { const d = await res.json(); if (d.error) msg = d.error; } catch (_) {}
      showToast(msg, 'error');
      return;
    }
    const data = await res.json();
    if (data.code === 'already_covered') showCoveredPapers(data);
    if (data.duplicate && data.existing_submission) {
      showToast('Already tracked — ' + data.existing_submission.status.replace(/_/g, ' '));
      return;
    }
    if (data.success) {
      const msg = isCustomScript
        ? 'Submitted custom script — pending generation pickup'
        : 'Submitted ' + data.count + ' paper' + (data.count !== 1 ? 's' : '') + ' — pending generation pickup';
      showToast(msg);
      urlsField.value = '';
      scriptField.value = '';
      instrField.value = '';
      if (pdfField) pdfField.value = '';
      if (privateCheckbox) privateCheckbox.checked = false;
      if (customScriptCheckbox) customScriptCheckbox.checked = false;
      // Optimistically render the new submission instead of re-fetching.
      // This avoids the failure mode where loadSubmissions() hits a CF Access
      // redirect and replaces the list with an error.
      const container = document.getElementById('submissions-container');
      if (container) {
        const urlsHtml = cleanUrls.map(u => '<div style="margin-bottom:4px"><div style="font-size:0.875rem">' + escapeHtml(u) + '</div><div style="font-size:0.7rem;color:var(--text-muted,#8b949e);font-style:italic">\\u23f3 Enriching metadata\\u2026</div></div>').join('');
        const instrHtml = instrText
          ? '<div style="font-size:0.75rem;color:var(--text-secondary);margin-top:2px;font-style:italic">' + escapeHtml(instrText.substring(0, 120)) + (instrText.length > 120 ? '...' : '') + '</div>'
          : '';
        const now = new Date().toISOString().replace('T', ' ').substring(0, 19) + ' UTC';
        const newRow = '<div style="padding:12px 0;border-bottom:1px solid var(--border-color,#30363d)">'
          + '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px">'
          + '<div style="flex:1">' + urlsHtml + instrHtml
          + '<div style="font-size:0.75rem;color:var(--text-secondary);margin-top:2px">' + now + '</div></div>'
          + '<span style="padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:600;background:#58a6ff22;color:#58a6ff;white-space:nowrap;margin-left:12px">Submitted</span>'
          + '</div></div>';
        // Remove empty-state placeholder if present
        const empty = container.querySelector('.empty-state');
        if (empty) empty.remove();
        container.insertAdjacentHTML('afterbegin', newRow);
      }
    } else {
      showToast(data.error || 'Failed to submit papers', 'error');
    }
  } catch (err) {
    showToast('Failed to submit: ' + err.message, 'error');
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = isCustomScript ? 'Submit Script' : 'Submit Papers';
    }
    // Reset form UI to paper mode
    if (customScriptCheckbox && customScriptCheckbox.checked) {
      customScriptCheckbox.checked = false;
      toggleCustomScriptMode();
    }
  }
}

// Issues
async function loadIssues() {
  // Skip if server-rendered content already present
  const ic = document.getElementById("issues-container");
  if (!ic || !ic.querySelector(".loading")) return;

  const container = document.getElementById('issues-container');
  try {
    const res = await fetch('/api/issues', {credentials: 'same-origin'});
    const data = await res.json();

    if (!data.issues || data.issues.length === 0) {
      container.innerHTML = '<div class="empty-state"><div class="empty-state-icon">💬</div><h3>No open issues</h3><p>All community issues have been addressed.</p></div>';
      return;
    }

    container.innerHTML = data.issues.map(issue => \`
      <div class="issue-item">
        <div class="issue-header">
          <div class="issue-title">
            <a href="\${issue.html_url}" target="_blank">\${issue.title}</a>
            <span class="issue-number">#\${issue.number}</span>
          </div>
        </div>
        <div class="issue-labels">
          \${(issue.labels || []).map(label => \`
            <span class="issue-label" style="background: #\${label.color}22; color: #\${label.color};">\${label.name}</span>
          \`).join('')}
        </div>
        <div class="issue-meta">
          Opened by \${issue.user?.login || 'unknown'} • \${new Date(issue.created_at).toLocaleDateString()}
        </div>
      </div>
    \`).join('');
  } catch (err) {
    container.innerHTML = '<div class="empty-state"><div class="empty-state-icon">⚠️</div><h3>Failed to load issues</h3><p>' + err.message + '</p></div>';
  }
}

// Private Drafts
function openNewPrivateDraft() {
  document.getElementById('pd-edit-id').value = '';
  document.getElementById('pd-title').value = '';
  document.getElementById('pd-content').value = '';
  document.getElementById('pd-modal-title').textContent = 'New Private Draft';
  document.getElementById('pd-modal').style.display = 'flex';
}

function openEditPrivateDraft(id, btn) {
  var card = btn.closest('.card');
  var fullEl = card.querySelector('.pd-full-content[data-id="' + id + '"]');
  var titleEl = card.querySelector('h3');
  document.getElementById('pd-edit-id').value = id;
  document.getElementById('pd-title').value = titleEl ? titleEl.textContent : '';
  document.getElementById('pd-content').value = fullEl ? fullEl.textContent : '';
  document.getElementById('pd-modal-title').textContent = 'Edit Private Draft';
  document.getElementById('pd-modal').style.display = 'flex';
}

function closePdModal() {
  document.getElementById('pd-modal').style.display = 'none';
}

async function savePrivateDraft() {
  var id = document.getElementById('pd-edit-id').value;
  var title = document.getElementById('pd-title').value.trim();
  var content = document.getElementById('pd-content').value;
  if (!title) { showToast('Title is required', 'error'); return; }
  try {
    var body = id
      ? { action: 'update', id: id, title: title, content: content }
      : { action: 'create', title: title, content: content };
    var res = await adminApiFetch('/api/private-drafts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    var data = await res.json();
    if (data.success) {
      showToast(id ? 'Draft updated' : 'Draft created');
      closePdModal();
      window.location.reload();
    } else {
      showToast(data.error || 'Failed to save', 'error');
    }
  } catch (err) {
    if (err.message === 'ACCESS_SESSION_EXPIRED') {
      showToast('Session expired — reloading...', 'error');
      setTimeout(function() { window.location.reload(); }, 1500);
      return;
    }
    showToast('Error: ' + err.message, 'error');
  }
}

async function deletePrivateDraftUI(id) {
  if (!confirm('Delete this private draft? This cannot be undone.')) return;
  try {
    var res = await adminApiFetch('/api/private-drafts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'delete', id: id }),
    });
    var data = await res.json();
    if (data.success) {
      showToast('Draft deleted');
      window.location.reload();
    } else {
      showToast(data.error || 'Failed to delete', 'error');
    }
  } catch (err) {
    if (err.message === 'ACCESS_SESSION_EXPIRED') {
      showToast('Session expired — reloading...', 'error');
      setTimeout(function() { window.location.reload(); }, 1500);
      return;
    }
    showToast('Error: ' + err.message, 'error');
  }
}
`;

// ============================================================================
// PRIVATE DRAFTS — owner-scoped personal notes, NEVER public
// ============================================================================

// Private drafts are stored in ADMIN_BUCKET under
//   private-drafts/{admin_id}/{draft_id}.json
// They are NEVER exposed via getDrafts(), manifest, RSS feed,
// delegation export, generation context, or any cross-admin path.

async function hasPrivateDrafts(env, adminId) {
  if (!adminId) return false;
  const list = await env.ADMIN_BUCKET.list({
    prefix: `private-drafts/${adminId}/`,
    limit: 1,
  });
  return list.objects.length > 0;
}

async function listPrivateDrafts(env, adminId) {
  if (!adminId) return [];
  const list = await env.ADMIN_BUCKET.list({
    prefix: `private-drafts/${adminId}/`,
  });
  // Batched parallel fetch (6 at a time) — workers cap simultaneous
  // open connections at 6 per request, so unlimited Promise.all
  // over many objects fails with "Response closed due to connection
  // limit". batchedMap stays under the cap.
  const reads = await batchedMap(list.objects, async obj => {
    try {
      const data = await env.ADMIN_BUCKET.get(obj.key);
      return data ? await data.json() : null;
    } catch (_) {
      return null;
    }
  });
  const drafts = reads.filter(Boolean);
  drafts.sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || ''));
  return drafts;
}

async function createPrivateDraft(env, adminId, adminEmail, body) {
  const id = `pd_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  const now = new Date().toISOString();
  const draft = {
    id,
    owner_id: adminId,
    owner_email: adminEmail,
    title: body.title || 'Untitled',
    content: body.content || '',
    created_at: now,
    updated_at: now,
  };
  const key = `private-drafts/${adminId}/${id}.json`;
  await env.ADMIN_BUCKET.put(key, JSON.stringify(draft));
  return { success: true, draft };
}

async function updatePrivateDraft(env, adminId, body) {
  const draftId = body.id;
  if (!draftId) return { error: 'Missing draft id' };
  const key = `private-drafts/${adminId}/${draftId}.json`;
  const existing = await env.ADMIN_BUCKET.get(key);
  if (!existing) return { error: 'Draft not found' };
  const draft = await existing.json();
  if (draft.owner_id !== adminId) return { error: 'Access denied' };
  if (body.title !== undefined) draft.title = body.title;
  if (body.content !== undefined) draft.content = body.content;
  draft.updated_at = new Date().toISOString();
  await env.ADMIN_BUCKET.put(key, JSON.stringify(draft));
  return { success: true, draft };
}

async function deletePrivateDraft(env, adminId, body) {
  const draftId = body.id;
  if (!draftId) return { error: 'Missing draft id' };
  const key = `private-drafts/${adminId}/${draftId}.json`;
  const existing = await env.ADMIN_BUCKET.get(key);
  if (!existing) return { error: 'Draft not found' };
  const draft = await existing.json();
  if (draft.owner_id !== adminId) return { error: 'Access denied' };
  await env.ADMIN_BUCKET.delete(key);
  return { success: true };
}

function privateDraftsPage(drafts, adminId) {
  if (drafts.length === 0) {
    return `<div class="page-header"><h1>Private Drafts</h1><p>Your personal notes — visible only to you, never published</p></div>
    <div style="margin-bottom:1rem"><button class="btn btn-primary" onclick="openNewPrivateDraft()">New Draft</button></div>
    <div class="empty-state"><div class="empty-state-icon">📝</div><h3>No private drafts</h3><p>Create a private draft to get started.</p></div>
    ${privateDraftsModal()}`;
  }
  const cards = drafts.map(d => `
    <div class="card" style="margin-bottom:1rem">
      <div style="display:flex;justify-content:space-between;align-items:flex-start">
        <div>
          <h3 style="margin:0 0 4px">${escapeHtml(d.title)}</h3>
          <div style="color:var(--text-secondary);font-size:0.75rem">
            Updated ${d.updated_at ? d.updated_at.substring(0, 16).replace('T', ' ') : 'Unknown'}
          </div>
        </div>
        <div style="display:flex;gap:6px">
          <button class="btn btn-secondary" style="font-size:0.75rem;padding:4px 10px" onclick="openEditPrivateDraft('${escapeHtml(d.id)}', this)">Edit</button>
          <button class="btn btn-secondary" style="font-size:0.75rem;padding:4px 10px;color:var(--danger)" onclick="deletePrivateDraftUI('${escapeHtml(d.id)}')">Delete</button>
        </div>
      </div>
      <div style="color:var(--text-secondary);font-size:0.875rem;margin-top:0.5rem;white-space:pre-wrap;line-height:1.55">${escapeHtml(d.content || '').substring(0, 500)}${(d.content || '').length > 500 ? '...' : ''}</div>
      <div class="pd-full-content" style="display:none" data-id="${escapeHtml(d.id)}">${escapeHtml(d.content || '')}</div>
    </div>
  `).join('');

  return `<div class="page-header"><h1>Private Drafts</h1><p>${drafts.length} personal note${drafts.length !== 1 ? 's' : ''} — visible only to you, never published</p></div>
  <div style="margin-bottom:1rem"><button class="btn btn-primary" onclick="openNewPrivateDraft()">New Draft</button></div>
  ${cards}
  ${privateDraftsModal()}`;
}

function privateDraftsModal() {
  return `
  <div id="pd-modal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:200;justify-content:center;align-items:center">
    <div style="background:var(--bg-secondary);border:1px solid var(--border-color);border-radius:12px;padding:1.5rem;width:90%;max-width:600px;max-height:80vh;overflow-y:auto">
      <h3 id="pd-modal-title" style="margin:0 0 1rem">New Private Draft</h3>
      <input type="hidden" id="pd-edit-id" value="">
      <div style="margin-bottom:1rem">
        <label style="display:block;font-size:0.813rem;color:var(--text-secondary);margin-bottom:4px">Title</label>
        <input id="pd-title" type="text" style="width:100%;padding:8px 12px;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;color:var(--text-primary);font-size:0.875rem" placeholder="Draft title">
      </div>
      <div style="margin-bottom:1rem">
        <label style="display:block;font-size:0.813rem;color:var(--text-secondary);margin-bottom:4px">Content</label>
        <textarea id="pd-content" rows="12" style="width:100%;padding:8px 12px;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;color:var(--text-primary);font-size:0.875rem;resize:vertical" placeholder="Your notes..."></textarea>
      </div>
      <div style="display:flex;gap:8px;justify-content:flex-end">
        <button class="btn btn-secondary" onclick="closePdModal()">Cancel</button>
        <button class="btn btn-primary" onclick="savePrivateDraft()">Save</button>
      </div>
    </div>
  </div>`;
}

// ============================================================================
// Private Podcasts — owner-scoped published episodes
// ============================================================================
async function listPrivatePodcasts(env, ownerId, ownerEmail) {
  const token = ownerEmail ? await ownerToken(ownerEmail) : ownerId;
  const prefix = `private-episodes/${token}/`;
  const listed = await env.ADMIN_BUCKET.list({ prefix });
  const mp3s = listed.objects.filter(o => o.key.endsWith('.mp3'));

  // Batched parallel sidecar JSON fetch (6 at a time) to stay
  // under the Worker simultaneous-connections cap.
  const episodes = await batchedMap(mp3s, async obj => {
      const stem = obj.key.replace(/\.mp3$/, '');
      const jsonKey = stem + '.json';
      const meta = {
        key: obj.key,
        title: obj.key,
        date: '',
        description: '',
        audio_url: `/api/private-media?key=${encodeURIComponent(obj.key)}`,
      };
      try {
        const metaObj = await env.ADMIN_BUCKET.get(jsonKey);
        if (metaObj) {
          const parsed = await metaObj.json();
          meta.title = parsed.title || meta.title;
          meta.date = parsed.publish_date || parsed.date || '';
          meta.description = parsed.description || '';
        }
      } catch (_) { /* ignore parse errors */ }
      return meta;
    });
  return { episodes };
}

async function deletePrivatePodcast(env, ownerId, ownerEmail, body) {
  const key = body.key;
  if (!key) return { error: 'Missing key' };
  const token = ownerEmail ? await ownerToken(ownerEmail) : ownerId;
  const expectedPrefix = `private-episodes/${token}/`;
  if (!key.startsWith(expectedPrefix)) {
    return { error: 'Forbidden: not your private podcast', status: 403 };
  }
  await env.ADMIN_BUCKET.delete(key);
  // Also delete companion files
  const stem = key.replace(/\.mp3$/, '');
  for (const ext of ['.json', '.txt', '.srt', '.png']) {
    await env.ADMIN_BUCKET.delete(stem + ext);
  }
  return { success: true, deleted: key };
}

function privatePodcastsPage(episodes) {
  if (episodes.length === 0) {
    return `<div class="page-header"><h1>Private Podcasts</h1><p>Your privately saved episodes — visible only to you</p></div>
    <div class="empty-state"><div class="empty-state-icon">🔒</div><h3>No private podcasts</h3><p>Save a draft as private to create one.</p></div>`;
  }
  const cards = episodes.map(ep => `
    <div class="card" style="margin-bottom:1rem">
      <div style="display:flex;justify-content:space-between;align-items:flex-start">
        <div>
          <h3 style="margin:0 0 4px">${escapeHtml(ep.title)}</h3>
          <div style="color:var(--text-secondary);font-size:0.75rem">${escapeHtml(ep.date || '')}</div>
        </div>
        <div style="display:flex;gap:6px">
          <button class="btn btn-secondary" style="font-size:0.75rem;padding:4px 10px;color:var(--danger)" onclick="deletePrivatePodcastUI('${escapeHtml(ep.key)}')">Delete</button>
        </div>
      </div>
      <div style="color:var(--text-secondary);font-size:0.875rem;margin-top:0.5rem">${escapeHtml((ep.description || '').substring(0, 300))}${(ep.description || '').length > 300 ? '...' : ''}</div>
      ${ep.audio_url ? `<div style="display:flex;align-items:center;gap:4px;margin-top:0.75rem">
        <button onclick="seekAudio(this,-60)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Rewind 1 min">⏪1m</button>
        <button onclick="seekAudio(this,-15)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Rewind 15s">⏪15s</button>
        <audio controls preload="none" style="flex:1;height:40px">
          <source src="${escapeHtml(ep.audio_url)}" type="audio/mpeg">
        </audio>
        <button onclick="seekAudio(this,15)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Forward 15s">15s⏩</button>
        <button onclick="seekAudio(this,60)" style="background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;padding:6px 8px;cursor:pointer;color:var(--text-primary);font-size:0.75rem" title="Forward 1 min">1m⏩</button>
      </div>` : ''}
    </div>
  `).join('');

  return `<div class="page-header"><h1>Private Podcasts</h1><p>${episodes.length} private episode${episodes.length !== 1 ? 's' : ''} — visible only to you</p></div>
  ${cards}`;
}

function adminsPage(admins, currentIdentity, cfAccessOk) {
  const rows = admins.map(a => {
    const caps = (a.capabilities || []).map(c =>
      `<span style="display:inline-block;padding:2px 6px;margin:1px 2px 1px 0;border-radius:4px;background:var(--bg-tertiary);font-size:0.7rem;border:1px solid var(--border-color)">${escapeHtml(c)}</span>`
    ).join('');
    const isSelf = (a.email || '').toLowerCase() === (currentIdentity.email || '').toLowerCase();
    return `<tr>
      <td style="padding:8px 10px;border-bottom:1px solid var(--border-color);font-family:monospace;font-size:0.85rem">
        ${escapeHtml(a.email || '')}
        ${isSelf ? '<span style="color:var(--accent);font-size:0.7rem;margin-left:8px">(you)</span>' : ''}
      </td>
      <td style="padding:8px 10px;border-bottom:1px solid var(--border-color)">${caps}</td>
      <td style="padding:8px 10px;border-bottom:1px solid var(--border-color);font-size:0.75rem;color:var(--text-secondary)">
        ${escapeHtml(a.added_by || '')}<br>
        <span style="color:var(--text-muted);font-size:0.7rem">${escapeHtml((a.added_at || '').substring(0,19).replace('T',' '))}</span>
      </td>
      <td style="padding:8px 10px;border-bottom:1px solid var(--border-color);font-size:0.75rem;color:var(--text-secondary)">${escapeHtml(a.notes || '')}</td>
      <td style="padding:8px 10px;border-bottom:1px solid var(--border-color);text-align:right">
        ${isSelf ? '<span style="color:var(--text-muted);font-size:0.75rem">protected</span>' :
          `<button class="btn btn-secondary" style="font-size:0.75rem;padding:4px 10px;color:var(--danger)" onclick="removeAdminUI('${escapeHtml(a.email)}')">Remove</button>`}
      </td>
    </tr>`;
  }).join('');

  // Default-check the capabilities a typical co-admin should have.
  // `admin` and `queue_refresh` stay opt-in to avoid accidental
  // privilege escalation.
  const defaultChecked = new Set(['manage_admins', 'submit', 'publish']);
  const capabilityCheckboxes = CAPABILITIES.map(c => `
    <label style="display:inline-flex;align-items:center;gap:4px;margin:4px 12px 4px 0;font-size:0.85rem">
      <input type="checkbox" name="cap" value="${escapeHtml(c)}"${defaultChecked.has(c) ? ' checked' : ''}> ${escapeHtml(c)}
    </label>`).join('');

  const cfBanner = cfAccessOk
    ? `<div style="background:rgba(0,168,84,0.08);border:1px solid rgba(0,168,84,0.3);color:#7ee;padding:10px 14px;border-radius:6px;margin-bottom:1rem;font-size:0.85rem">
        <strong>Cloudflare Access integration: active.</strong>
        Adding an admin here will also add their email to the CF Access
        policy so they can log in.
      </div>`
    : `<div style="background:rgba(229,9,20,0.08);border:1px solid rgba(229,9,20,0.3);color:#fdb;padding:10px 14px;border-radius:6px;margin-bottom:1rem;font-size:0.85rem">
        <strong>Cloudflare Access integration: not configured.</strong>
        Adding an admin here records their capability set in the worker,
        but you must <em>also</em> add their email to the CF Access policy
        in the Cloudflare dashboard for them to be able to log in.
        Configure <code>CF_API_TOKEN</code>, <code>CF_ACCOUNT_ID</code>,
        <code>CF_ACCESS_APP_UUID</code>, <code>CF_ACCESS_POLICY_UUID</code>
        on the worker to enable end-to-end management.
      </div>`;

  return `<div class="page-header"><h1>Admins</h1>
    <p>Who can log in to <code>admin.podcast.do-not-panic.com</code>
    and what they can do.</p></div>

  ${cfBanner}

  <div class="card" style="margin-bottom:1.5rem;padding:1rem">
    <h3 style="margin:0 0 0.75rem;font-size:1rem">Add admin</h3>
    <form id="add-admin-form" onsubmit="addAdminUI(event)">
      <div style="display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap">
        <div style="flex:1;min-width:240px">
          <label style="display:block;font-size:0.75rem;color:var(--text-secondary);margin-bottom:4px">Gmail (or any email)</label>
          <input id="add-admin-email" type="email" required placeholder="user@gmail.com"
            style="width:100%;padding:8px 10px;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;color:var(--text-primary);font-family:monospace">
        </div>
        <div style="flex:2;min-width:280px">
          <label style="display:block;font-size:0.75rem;color:var(--text-secondary);margin-bottom:4px">Capabilities</label>
          <div>${capabilityCheckboxes}</div>
        </div>
      </div>
      <div style="margin-top:0.75rem">
        <label style="display:block;font-size:0.75rem;color:var(--text-secondary);margin-bottom:4px">Notes (optional)</label>
        <input id="add-admin-notes" type="text"
          placeholder="e.g. co-host, intern, contractor for X project"
          style="width:100%;padding:8px 10px;background:var(--bg-tertiary);border:1px solid var(--border-color);border-radius:6px;color:var(--text-primary);font-size:0.85rem">
      </div>
      <div style="margin-top:0.75rem;display:flex;align-items:center;gap:8px">
        <button type="submit" class="btn btn-primary">Add admin</button>
        <span id="add-admin-status" style="font-size:0.8rem;color:var(--text-secondary)"></span>
      </div>
    </form>
  </div>

  <table style="width:100%;border-collapse:collapse">
    <thead><tr style="text-align:left;font-size:0.75rem;color:var(--text-secondary);text-transform:uppercase">
      <th style="padding:8px 10px;border-bottom:1px solid var(--border-color)">Email</th>
      <th style="padding:8px 10px;border-bottom:1px solid var(--border-color)">Capabilities</th>
      <th style="padding:8px 10px;border-bottom:1px solid var(--border-color)">Added</th>
      <th style="padding:8px 10px;border-bottom:1px solid var(--border-color)">Notes</th>
      <th style="padding:8px 10px;border-bottom:1px solid var(--border-color);text-align:right">Action</th>
    </tr></thead>
    <tbody>${rows || '<tr><td colspan="5" style="padding:14px;color:var(--text-secondary)">No admins yet — first authenticated user is treated as full admin.</td></tr>'}</tbody>
  </table>

  <script>
  async function addAdminUI(ev) {
    ev.preventDefault();
    const email = document.getElementById('add-admin-email').value.trim();
    const caps = [...document.querySelectorAll('input[name="cap"]:checked')]
      .map(el => el.value);
    const notes = document.getElementById('add-admin-notes').value.trim();
    const status = document.getElementById('add-admin-status');
    status.textContent = 'Saving…';
    try {
      const r = await fetch('/api/admins', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, capabilities: caps, notes }),
      });
      const j = await r.json();
      if (j.error) { status.textContent = 'Error: ' + j.error; return; }
      const cf = j.cf_access || {};
      if (cf.reason === 'not_configured') {
        status.textContent = 'Added to worker allowlist. Remember to add to CF Access manually.';
      } else if (cf.error) {
        status.textContent = 'Added to allowlist, but CF Access update failed: ' + cf.error;
      } else if (cf.already) {
        status.textContent = 'Added to allowlist (already in CF Access).';
      } else {
        status.textContent = 'Added.';
      }
      setTimeout(() => location.reload(), 1200);
    } catch (e) { status.textContent = 'Error: ' + e.message; }
  }
  async function removeAdminUI(email) {
    if (!confirm('Remove ' + email + ' from admins?')) return;
    const r = await fetch('/api/admins?email=' + encodeURIComponent(email), { method: 'DELETE' });
    const j = await r.json();
    if (j.error) { alert('Error: ' + j.error); return; }
    location.reload();
  }
  </script>`;
}

// ============================================================================
// Authenticated private media route
// Streams private podcast assets from ADMIN_BUCKET with owner-scoping.
// Supports Range requests for audio seeking in the admin UI.
// ============================================================================
async function handlePrivateMedia(request, env) {
  const identity = getAdminIdentity(request);
  const url = new URL(request.url);
  const key = url.searchParams.get('key');

  if (!key) {
    return new Response(JSON.stringify({ error: 'Missing key parameter' }), {
      status: 400,
      headers: { 'Content-Type': 'application/json' },
    });
  }

  // Verify the key belongs to the requesting admin
  const token = identity.email ? await ownerToken(identity.email) : identity.id;
  const expectedPrefix = `private-episodes/${token}/`;
  if (!key.startsWith(expectedPrefix)) {
    return new Response(JSON.stringify({ error: 'Forbidden' }), {
      status: 403,
      headers: { 'Content-Type': 'application/json' },
    });
  }

  // Support Range requests for audio seeking
  const rangeHeader = request.headers.get('Range');
  let object;

  if (rangeHeader) {
    const match = rangeHeader.match(/bytes=(\d+)-(\d*)/);
    if (match) {
      const start = parseInt(match[1]);
      const end = match[2] ? parseInt(match[2]) : undefined;
      const range = end !== undefined
        ? { offset: start, length: end - start + 1 }
        : { offset: start };
      object = await env.ADMIN_BUCKET.get(key, { range });
    } else {
      object = await env.ADMIN_BUCKET.get(key);
    }
  } else {
    object = await env.ADMIN_BUCKET.get(key);
  }

  if (!object) {
    return new Response('Not found', { status: 404 });
  }

  const headers = new Headers();
  object.writeHttpMetadata(headers);
  headers.set('Accept-Ranges', 'bytes');
  headers.set('Cache-Control', 'private, no-store');

  if (rangeHeader && object.range) {
    const r = object.range;
    const offset = r.offset || 0;
    const length = r.length || (object.size - offset);
    const end = offset + length - 1;
    headers.set('Content-Range', `bytes ${offset}-${end}/${object.size}`);
    headers.set('Content-Length', String(length));
    return new Response(object.body, { status: 206, headers });
  }

  headers.set('Content-Length', String(object.size));
  return new Response(object.body, { headers });
}

// ============================================================================
// WORKER HANDLER
// ============================================================================
export {
  displayTitle, humanizeSlug, OPAQUE_ID_RE,
  hasPrivateDrafts, listPrivateDrafts, createPrivateDraft,
  updatePrivateDraft, deletePrivateDraft,
  listPrivatePodcasts, deletePrivatePodcast,
  deriveSourceIdentities, dedupeSubmissionsForUi,
  draftVersionTag,
  ADMIN_CANONICAL_HOST, WORKERS_DEV_SUFFIX, DEV_HOSTS,
};

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const hostname = url.hostname;
    const path = url.pathname;

    // Canonical host enforcement: redirect workers.dev → canonical admin host
    if (hostname.endsWith(WORKERS_DEV_SUFFIX)) {
      const target = new URL(url);
      target.hostname = ADMIN_CANONICAL_HOST;
      target.port = '';
      target.protocol = 'https:';
      return Response.redirect(target.toString(), 301);
    }

    // Allow canonical host and dev/test hosts; reject everything else
    const isDev = DEV_HOSTS.has(hostname);
    if (hostname !== ADMIN_CANONICAL_HOST && !isDev) {
      return new Response('Not found', { status: 404 });
    }

    // Defense-in-depth: require CF Access JWT on canonical host.
    // Dev/test hosts skip this check for local development ergonomics.
    if (!isDev && !request.headers.get('Cf-Access-Jwt-Assertion')) {
      return new Response('Unauthorized', { status: 403 });
    }

    // CORS headers for API
    const corsHeaders = {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type',
    };

    if (request.method === 'OPTIONS') {
      return new Response(null, { headers: corsHeaders });
    }

    try {
      // Private media route — returns raw binary, not JSON
      if (path === '/api/private-media') {
        return await handlePrivateMedia(request, env);
      }

      // API Routes
      if (path.startsWith('/api/')) {
        const apiResponse = await handleAPI(path, request, env, ctx);
        return new Response(JSON.stringify(apiResponse), {
          headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0', ...corsHeaders }
        });
      }

      // Page Routes
      let html;
      const adminIdentity = getAdminIdentity(request);
      const adminHasPrivateDrafts = await hasPrivateDrafts(env, adminIdentity.id);
      const adminsDoc = await loadAdmins(env);
      const canManageAdmins = hasCapability(
        adminIdentity, 'manage_admins', adminsDoc.admins
      );
      const navCtx = {
        hasPrivateDrafts: adminHasPrivateDrafts,
        canManageAdmins,
      };

      // Handle dynamic conference routes
      const confMatch = path.match(/^\/conference\/([a-z0-9]+)$/);

      switch (path) {
        case '/':
          const stats = await getDashboardStats(env);
          html = baseHTML('Dashboard', dashboardPage(stats), 'dashboard', navCtx);
          break;
        case '/drafts':
          const draftsData = await getDrafts(env);
          const draftsSubs = await getSubmissions(env);
          html = baseHTML('Drafts', draftsPageWithData(draftsData, draftsSubs), 'drafts', navCtx);
          break;
        case '/queue':
          const queueData = await getQueue(env);
          const queueSubs = await getSubmissions(env);
          html = baseHTML('Queue', queuePageWithData(queueData, queueSubs), 'queue', navCtx);
          break;
        case '/conferences':
          html = baseHTML('Conferences', conferencesPage(), 'conferences', navCtx);
          break;
        case '/submit':
          const submitSubs = await getSubmissions(env);
          html = baseHTML('Submit', submitPage(submitSubs), 'submit', navCtx);
          break;
        case '/issues':
          const issuesData = await getIssues();
          html = baseHTML('Issues', issuesPageWithData(issuesData), 'issues', navCtx);
          break;
        case '/automation':
          const systemdData = {
            adminEmail: adminIdentity.email,
            adminId: adminIdentity.id,
            service: generateSystemdService(adminIdentity.id),
            timer: generateSystemdTimer(),
            envFile: generateEnvFile(),
            installCommands: generateInstallCommands(),
          };
          html = baseHTML('Automation', automationPage(systemdData), 'automation', navCtx);
          break;
        case '/private-drafts': {
          const pdList = await listPrivateDrafts(env, adminIdentity.id);
          html = baseHTML('Private Drafts', privateDraftsPage(pdList, adminIdentity.id), 'private-drafts', { hasPrivateDrafts: pdList.length > 0 || true });
          break;
        }
        case '/private-podcasts': {
          const ppData = await listPrivatePodcasts(env, adminIdentity.id, adminIdentity.email);
          html = baseHTML('Private Podcasts', privatePodcastsPage(ppData.episodes || []), 'private-podcasts', navCtx);
          break;
        }
        case '/admins': {
          if (!canManageAdmins) {
            html = baseHTML('Forbidden',
              `<div class="empty-state"><div class="empty-state-icon">🔒</div>
                <h3>Forbidden</h3>
                <p>You need the <code>manage_admins</code> capability to view
                this page. Ask an existing admin to grant it.</p></div>`,
              '', navCtx);
            break;
          }
          html = baseHTML('Admins',
            adminsPage(adminsDoc.admins || [], adminIdentity, cfAccessConfigured(env)),
            'admins', navCtx);
          break;
        }
        default:
          if (confMatch) {
            const confId = confMatch[1];
            const conf = CONFERENCES[confId];
            html = baseHTML(conf ? conf.name : 'Conference', conferenceDetailPage(confId), 'conferences', navCtx);
          } else {
            html = baseHTML('Not Found', '<div class="empty-state"><div class="empty-state-icon">404</div><h3>Page not found</h3><p><a href="/">Return to dashboard</a></p></div>', '', navCtx);
          }
      }

      return new Response(html, {
        headers: { 'Content-Type': 'text/html', 'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0' }
      });

    } catch (error) {
      console.error('Worker error:', error);
      return new Response(JSON.stringify({ error: error.message }), {
        status: 500,
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0' }
      });
    }
  }
};

// ============================================================================
// API HANDLERS
// ============================================================================
async function handleAPI(path, request, env, ctx) {
  switch (path) {
    case '/api/drafts':
      return await getDrafts(env);

    case '/api/queue':
      return await getQueue(env);

    case '/api/delegation':
      return await getDelegationExport(env);

    case '/api/version':
      return { release: ADMIN_RELEASE_TAG };

    case '/api/submissions':
      return await getSubmissions(env);

    case '/api/issues':
      return await getIssues();

    case '/api/submit':
      if (request.method !== 'POST') return { error: 'Method not allowed' };
      return await submitPapers(request, env, ctx);

    case '/api/upload-pdf':
      if (request.method !== 'POST') return { error: 'Method not allowed' };
      return await uploadPdf(request, env);

    case '/api/submissions/enrich':
      if (request.method !== 'POST') return { error: 'Method not allowed' };
      return await triggerEnrichment(request, env, ctx);

    case '/api/submissions/status':
      if (request.method !== 'POST') return { error: 'Method not allowed' };
      return await updateSubmissionStatus(request, env);

    case '/api/review':
      if (request.method !== 'POST') return { error: 'Method not allowed' };
      return await reviewDraft(request, env);

    case '/api/publish':
      return await handlePublishAPI(request, env);

    case '/api/generate':
      if (request.method !== 'POST') return { error: 'Method not allowed' };
      return await generatePodcast(request, env, ctx);

    case '/api/systemd': {
      const identity = getAdminIdentity(request);
      return {
        admin_email: identity.email,
        admin_id: identity.id,
        service: generateSystemdService(identity.id),
        timer: generateSystemdTimer(),
        env_file: generateEnvFile(),
        install_commands: generateInstallCommands(),
      };
    }

    case '/api/private-drafts': {
      const pdIdentity = getAdminIdentity(request);
      if (request.method === 'POST') {
        const body = await request.json();
        const action = body.action || 'create';
        if (action === 'create') return await createPrivateDraft(env, pdIdentity.id, pdIdentity.email, body);
        if (action === 'update') return await updatePrivateDraft(env, pdIdentity.id, body);
        if (action === 'delete') return await deletePrivateDraft(env, pdIdentity.id, body);
        return { error: 'Unknown action' };
      }
      const pdList = await listPrivateDrafts(env, pdIdentity.id);
      return { drafts: pdList };
    }

    case '/api/private-podcasts': {
      const ppIdentity = getAdminIdentity(request);
      if (request.method === 'DELETE') {
        const body = await request.json();
        return await deletePrivatePodcast(env, ppIdentity.id, ppIdentity.email, body);
      }
      return await listPrivatePodcasts(env, ppIdentity.id, ppIdentity.email);
    }

    case '/api/revisions': {
      const url = new URL(request.url);
      const episodeKey = url.searchParams.get('episode_key');
      if (!episodeKey) return { error: 'Missing episode_key parameter' };
      return await getRevisions(env, episodeKey);
    }

    case '/api/admins': {
      // Manage the in-worker capability allowlist + (optionally) the
      // Cloudflare Access policy. All mutations require
      // manage_admins; the GET is also gated so listing membership
      // doesn't leak to anyone who happens to be past CF Access.
      const adminIdent = getAdminIdentity(request);
      const doc = await loadAdmins(env);
      if (!hasCapability(adminIdent, 'manage_admins', doc.admins)) {
        return { error: 'Forbidden: manage_admins capability required' };
      }
      const url = new URL(request.url);
      if (request.method === 'GET') {
        return {
          admins: doc.admins || [],
          capabilities: CAPABILITIES,
          cf_access_configured: cfAccessConfigured(env),
        };
      }
      if (request.method === 'POST') {
        let body;
        try { body = await request.json(); }
        catch (_) { return { error: 'Invalid JSON' }; }
        let normalized;
        try {
          normalized = validateAdminInput(body.email, body.capabilities);
        } catch (e) {
          return { error: e.message };
        }
        const updated = upsertAdmin(
          doc, normalized, adminIdent.email, body.notes || ''
        );
        await saveAdmins(env, updated);
        const cfResult = await addToCFAccess(env, normalized.email)
          .catch(e => ({ ok: false, error: e.message }));
        return {
          ok: true,
          admin: updated.admins.find(
            a => a.email === normalized.email
          ),
          cf_access: cfResult,
        };
      }
      if (request.method === 'DELETE') {
        const email = url.searchParams.get('email')
          || (await request.json().catch(() => ({}))).email;
        if (!email) return { error: 'Missing email' };
        // Refuse to remove yourself — recovery is annoying.
        if (email.toLowerCase() === (adminIdent.email || '').toLowerCase()) {
          return { error: 'Cannot remove your own admin entry' };
        }
        const { doc: updated, removed } = removeAdmin(doc, email);
        if (!removed) return { error: 'Admin not found', email };
        await saveAdmins(env, updated);
        const cfResult = await removeFromCFAccess(env, email)
          .catch(e => ({ ok: false, error: e.message }));
        return { ok: true, removed_email: email, cf_access: cfResult };
      }
      return { error: 'Method not allowed' };
    }

    default:
      return { error: 'Not found' };
  }
}

// Dashboard stats
async function getDashboardStats(env) {
  const stats = {
    pendingDrafts: 0,
    queueSize: 0,
    submissions: 0,
    openIssues: 0
  };

  try {
    // Run dashboard data fetches in parallel — they're independent.
    // Previous code awaited each one sequentially, so the dashboard
    // load latency was the SUM of (drafts walk + queue read + R2 list
    // + GitHub fetch). Promise.all makes it max() instead of sum().
    const [draftsResult, queueData, submissionsList, issuesRes] = await Promise.all([
      getDrafts(env),
      env.ADMIN_BUCKET.get('queue/latest.json'),
      env.ADMIN_BUCKET.list({ prefix: 'submissions/' }),
      fetch(`https://api.github.com/repos/${GITHUB_REPO}/issues?state=open&per_page=100`, {
        headers: { 'User-Agent': 'AI-Post-Transformers-Admin' },
      }).catch(() => null),
    ]);

    stats.pendingDrafts = (draftsResult.drafts || []).length;

    if (queueData) {
      const queue = await queueData.json();
      stats.queueSize = normalizeQueuePayload(queue).papers.length;
    }

    stats.submissions = submissionsList.objects.length;

    try {
      if (issuesRes && issuesRes.ok) {
        const issues = await issuesRes.json();
        stats.openIssues = issues.length;
      }
    } catch (e) {
      // Ignore GitHub errors for stats
    }
  } catch (e) {
    console.error('Stats error:', e);
  }

  return stats;
}

// Get drafts from manifest.json in ADMIN_BUCKET
async function getDrafts(env) {
  try {
    // Read manifest.json for full episode metadata
    const manifestData = await env.ADMIN_BUCKET.get('manifest.json');
    let manifest = { drafts: [], conferences: {} };
    if (manifestData) {
      manifest = await manifestData.json();
    }

    // Get list of draft MP3s from PODCAST_BUCKET — parallel with
    // publish job fetch and the episodes/ listing.  We need the
    // episodes/ listing because old drafts that were already
    // published months ago via the legacy path don't get any
    // publish_job record AND don't get cleaned up from drafts/,
    // so without this filter they pile up as fake "pending"
    // drafts (over 100 of them, which made the admin look broken).
    // Note: published episodes live at episodes/{filename}.mp3 in
    // the public R2 bucket, NOT at public/. The public/ prefix is
    // empty for MP3s — episode audio always uses episodes/.
    // R2 list() returns a maximum of 1000 objects per call. Our
    // episodes/ prefix has 2600+ objects, so a single list() call
    // misses most of them. We paginate via the `cursor` returned
    // when the result is truncated. This is essential for the
    // stale-draft filter to work correctly — without it, drafts
    // whose published episode was uploaded later in the bucket
    // listing get missed and render as fake pending drafts.
    async function listAllMp3Basenames(prefix) {
      const out = new Set();
      let cursor = undefined;
      // Cap iterations so a misbehaving listing can't loop forever.
      for (let i = 0; i < 20; i++) {
        const opts = cursor ? { prefix, cursor } : { prefix };
        const page = await env.PODCAST_BUCKET.list(opts);
        for (const obj of page.objects || []) {
          if (!obj.key.endsWith('.mp3')) continue;
          const base = obj.key.split('/').pop().replace(/\.mp3$/, '');
          if (base) out.add(base);
        }
        if (!page.truncated) break;
        cursor = page.cursor;
        if (!cursor) break;
      }
      return out;
    }

    // CF Workers free tier caps subrequests per invocation at 50.
    // Each per-job R2 GET in listPublishJobs costs one — with 100+
    // jobs that alone blows the budget. Cap the publish-jobs read
    // to a small recent window since old completed jobs aren't
    // needed for the drafts page filter.
    //
    // Paginate drafts/ list — R2 returns up to 1000 per call, and
    // drafts/ has more total objects (mp3 + companion files at ~5x
    // the MP3 count). Without pagination the listing is truncated
    // and recent drafts get cut off, surfacing as orphans in the
    // submission-card fallback path.
    let list = { objects: [] };
    {
      let cursor = undefined;
      for (let i = 0; i < 5; i++) {
        const opts = cursor ? { prefix: 'drafts/', cursor } : { prefix: 'drafts/' };
        const page = await env.PODCAST_BUCKET.list(opts);
        list.objects = list.objects.concat(page.objects || []);
        if (!page.truncated) break;
        if (!page.cursor) break;
        cursor = page.cursor;
      }
    }
    let publishJobs = [];
    let publishedBasenames = new Set();
    try {
      // Single list() of episodes/ — first 1000 items only.
      // Pagination across 2600+ objects costs 3 subrequests but
      // the recent episodes (newest = relevant for orphan check)
      // sit alphabetically across pages. Trust manifest as the
      // primary authority below; this is a belt-and-suspenders.
      const episodesList = await env.PODCAST_BUCKET.list({ prefix: 'episodes/' });
      for (const obj of (episodesList.objects || [])) {
        if (!obj.key.endsWith('.mp3')) continue;
        const base = obj.key.split('/').pop().replace(/\.mp3$/, '');
        if (base) publishedBasenames.add(base);
      }
    } catch (_) { /* non-fatal */ }
    try {
      // Cap publish_jobs read to a small recent window. Older
      // completed jobs are filtered via the publishedBasenames
      // episodes/ check. Sort by key DESC since job ids encode
      // timestamps (pub_YYYY_MM_DD_HHMMSS).
      const PUBLISH_JOB_READ_CAP = 8;
      const jobsList = await env.ADMIN_BUCKET.list({ prefix: 'publish-jobs/' });
      const recentKeys = (jobsList.objects || [])
        .map(o => o.key)
        .sort((a, b) => b.localeCompare(a))
        .slice(0, PUBLISH_JOB_READ_CAP);
      const jobReads = await batchedMap(recentKeys, async key => {
        try {
          const r = await env.ADMIN_BUCKET.get(key);
          return r ? await r.json() : null;
        } catch (_) {
          return null;
        }
      });
      publishJobs = jobReads.filter(Boolean).map(summarizePublishJob);
    } catch (_) { /* non-fatal */ }
    const latestPublishJobByDraft = new Map();
    for (const job of publishJobs) {
      if (!job?.draft_key) continue;
      const current = latestPublishJobByDraft.get(job.draft_key);
      if (!current || (job.created_at || '') > (current.created_at || '')) {
        latestPublishJobByDraft.set(job.draft_key, job);
      }
    }

    // First pass: figure out which drafts need a sidecar fetch.
    const mp3s = list.objects.filter(o => o.key.endsWith('.mp3'));
    const needsSidecar = [];
    const matched = new Map();
    for (const obj of mp3s) {
      const filename = obj.key.split('/').pop();
      const baseName = filename.replace('.mp3', '');
      let episode = null;
      if (manifest.drafts) {
        episode = manifest.drafts.find(ep => {
          if (ep.draft_key === obj.key) return true;
          if (ep.filename === filename) return true;
          if (ep.basename === baseName) return true;
          if (baseName === `ep${ep.id}`) return true;
          return false;
        });
      }
      matched.set(obj.key, episode);
      if (!episode || !episode.description) {
        needsSidecar.push(obj.key);
      }
    }

    // Batched sidecar fetch (6 at a time) to stay under the Worker
    // simultaneous-connections cap (6 per request).
    const sidecarMap = new Map();
    const sidecarReads = await batchedMap(needsSidecar, async key => {
      try {
        const r = await env.PODCAST_BUCKET.get(
          key.replace(/\.mp3$/, '.json'));
        return [key, r ? await r.json() : null];
      } catch (_) {
        return [key, null];
      }
    });
    for (const [key, sidecar] of sidecarReads) {
      if (sidecar) sidecarMap.set(key, sidecar);
    }

    const drafts = [];
    for (const obj of mp3s) {
      const episode = matched.get(obj.key);
      const sidecar = sidecarMap.get(obj.key) || null;
      const draft = {
        key: obj.key,
        title: episode?.title || sidecar?.title || null,
        date: episode?.date || obj.uploaded?.toISOString().split('T')[0] || 'Unknown',
        duration: episode?.duration || 'Unknown',
        description: episode?.description || sidecar?.description || '',
        audioUrl: `${PODCAST_DOMAIN}/${obj.key}`,
        episodeId: episode?.id || sidecar?.episode_id || null,
        publish_job: summarizePublishJob(latestPublishJobByDraft.get(obj.key)),
        revision: episode?.revision || null,
        revision_state: episode?.revision_state || null,
        episode_key: episode?.episode_key || null,
        source_urls: episode?.source_urls || sidecar?.source_urls || [],
      };
      // Resolve display title through the fallback chain so opaque
      // identifiers like "ep102" never surface as the primary label.
      draft.title = displayTitle(draft);
      drafts.push(draft);
    }

    // Filter out superseded and rejected revisions from default view.
    // Cross-reference episodes/ — same-basename MP3 there means the
    // episode is already published and this drafts/ MP3 is a stale
    // leftover. Pagination is capped to 1000 (first page only) due
    // to subrequest budget; manifest revision_state is the primary
    // authority.
    const activeDrafts = drafts.filter(d => {
      const rs = d.revision_state;
      if (rs === 'superseded' || rs === 'rejected') return false;
      if (rs === 'published') return false;
      if (d.publish_job && d.publish_job.state === 'publish_completed') return false;
      if (d.key) {
        const base = d.key.split('/').pop().replace(/\.mp3$/, '');
        if (base && publishedBasenames.has(base)) return false;
      }
      return true;
    });

    // Expose publishedBasenames so the submission-card fallback can
    // also filter orphan submissions whose draft_stem points at an
    // already-published episode. Without this, removing the bucket
    // draft from activeDrafts just lets the submission render as a
    // fallback card — net no change in count.
    return {
      drafts: activeDrafts,
      all_drafts: drafts,
      published_basenames: Array.from(publishedBasenames),
      _diag: {
        list_objects_count: (list.objects || []).length,
        mp3_count: mp3s.length,
        manifest_drafts_count: (manifest.drafts || []).length,
        sidecar_reads: needsSidecar.length,
        published_basenames_count: publishedBasenames.size,
        stale_check: drafts
          .filter(d => d.title && (d.title.includes('Nemotron-Labs-3-Puzzle-75B-A9B') || d.title.includes('internal.do-not-panic')))
          .map(d => ({
            title: d.title,
            key: d.key,
            source: d.key ? 'drafts/' : 'unknown',
            has_manifest_entry: !!matched.get(d.key),
            has_sidecar: !!sidecarMap.get(d.key),
          })),
      },
    };
  } catch (error) {
    return { error: error.message, drafts: [] };
  }
}

async function getRevisions(env, episodeKey) {
  try {
    const manifestData = await env.ADMIN_BUCKET.get('manifest.json');
    let manifest = { drafts: [], conferences: {} };
    if (manifestData) manifest = await manifestData.json();

    const list = await env.PODCAST_BUCKET.list({ prefix: 'drafts/' });
    const publishJobs = await listPublishJobs(env);
    const latestPublishJobByDraft = new Map();
    for (const job of publishJobs) {
      if (!job?.draft_key) continue;
      const current = latestPublishJobByDraft.get(job.draft_key);
      if (!current || (job.created_at || '') > (current.created_at || '')) {
        latestPublishJobByDraft.set(job.draft_key, job);
      }
    }

    const revisions = [];
    for (const obj of list.objects) {
      if (!obj.key.endsWith('.mp3')) continue;
      const filename = obj.key.split('/').pop();
      const baseName = filename.replace('.mp3', '');

      let episode = null;
      if (manifest.drafts) {
        episode = manifest.drafts.find(ep => {
          if (ep.draft_key === obj.key) return true;
          if (ep.filename === filename) return true;
          if (ep.basename === baseName) return true;
          if (baseName === `ep${ep.id}`) return true;
          return false;
        });
      }

      if (!episode || episode.episode_key !== episodeKey) continue;

      let sidecar = null;
      if (!episode.description) {
        try {
          const sidecarKey = obj.key.replace(/\.mp3$/, '.json');
          const sidecarData = await env.PODCAST_BUCKET.get(sidecarKey);
          if (sidecarData) sidecar = await sidecarData.json();
        } catch (_) {}
      }

      const job = latestPublishJobByDraft.get(obj.key);
      const draft = {
        key: obj.key,
        title: episode?.title || sidecar?.title || null,
        date: episode?.date || obj.uploaded?.toISOString().split('T')[0] || 'Unknown',
        duration: episode?.duration || 'Unknown',
        description: episode?.description || sidecar?.description || '',
        audioUrl: `${PODCAST_DOMAIN}/${obj.key}`,
        episodeId: episode?.id || sidecar?.episode_id || null,
        publish_job: summarizePublishJob(job),
        revision: episode?.revision || null,
        revision_state: episode?.revision_state || null,
        episode_key: episode?.episode_key || null,
        source_urls: episode?.source_urls || sidecar?.source_urls || [],
        visibility: (job && job.visibility === 'private') ? 'private' : 'public',
      };
      draft.title = displayTitle(draft);
      revisions.push(draft);
    }

    revisions.sort((a, b) => (a.revision || 0) - (b.revision || 0));
    return { revisions, episode_key: episodeKey };
  } catch (error) {
    return { error: error.message, revisions: [] };
  }
}

// Get editorial queue
async function getQueue(env) {
  try {
    const queueData = await env.ADMIN_BUCKET.get('queue/latest.json');
    if (!queueData) {
      return normalizeQueuePayload(null);
    }
    const queue = await queueData.json();
    return normalizeQueuePayload(queue);
  } catch (error) {
    return { error: error.message, papers: [] };
  }
}

async function getDelegationExport(env) {
  try {
    const delegationData = await env.ADMIN_BUCKET.get('delegation/admin/latest.json');
    if (delegationData) {
      return await delegationData.json();
    }

    const queueData = await env.ADMIN_BUCKET.get('queue/latest.json');
    const queue = queueData ? normalizeQueuePayload(await queueData.json())
      : normalizeQueuePayload(null);

    return {
      manifest: {
        version: 0,
        jobs: [],
        volunteers: [],
        metrics: {
          jobs_claimed: 0,
          jobs_released: 0,
          jobs_succeeded: 0,
          jobs_failed: 0,
          by_volunteer: {},
          by_locale: {},
        },
      },
      admin_queue: queue,
      trust_boundaries: {
        trusted_operator: 'authoritative operator control plane',
        trusted_workers: 'authenticated workers claim from live state',
        static_exports: 'semi-trusted copies, never claim from them',
      },
    };
  } catch (error) {
    return {
      error: error.message,
      manifest: { version: 0, jobs: [], volunteers: [], metrics: {} },
      admin_queue: normalizeQueuePayload(null),
    };
  }
}

function normalizeQueuePayload(queue) {
  if (!queue) {
    return { papers: [], sections: {}, counts: {} };
  }

  if (Array.isArray(queue)) {
    return { papers: queue, sections: {}, counts: {} };
  }

  if (Array.isArray(queue.papers)) {
    return {
      papers: queue.papers,
      sections: queue.sections || {},
      counts: queue.counts || {},
      exported_at: queue.exported_at,
    };
  }

  const papers = [];
  const sections = {};
  const counts = {};

  for (const [sectionName, records] of Object.entries(queue)) {
    if (!Array.isArray(records)) {
      continue;
    }
    sections[sectionName] = records;
    counts[sectionName] = records.length;
    for (const record of records) {
      papers.push({
        queue_section: sectionName,
        score: queueScore(record),
        ...record,
      });
    }
  }

  return { papers, sections, counts };
}

function queueScore(record) {
  for (const key of ['max_axis_score', 'public_interest_score', 'memory_score']) {
    const value = record?.[key];
    if (typeof value === 'number') {
      return value;
    }
  }
  return 0;
}

// Get submissions — returns full records with status and R2 key
async function getSubmissions(env) {
  try {
    const submissions = dedupeSubmissionsForUi(await listSubmissionRecords(env));
    return { submissions: submissions.slice(0, 100) };
  } catch (error) {
    return { error: error.message, submissions: [] };
  }
}

// Get GitHub issues
async function getIssues() {
  try {
    const res = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/issues?state=open&per_page=50`, {
      headers: { 'User-Agent': 'AI-Post-Transformers-Admin' }
    });

    if (!res.ok) {
      return { error: 'Failed to fetch issues', issues: [] };
    }

    const issues = await res.json();
    return { issues };
  } catch (error) {
    return { error: error.message, issues: [] };
  }
}

// ============================================================================
// SUBMISSION METADATA ENRICHMENT
// ============================================================================

// Extract arXiv ID from various URL formats.
// Supports /abs/, /pdf/, and bare IDs like 2401.12345 or 2401.12345v2.
function extractArxivId(url) {
  try {
    const u = new URL(url);
    if (['arxiv.org', 'www.arxiv.org', 'export.arxiv.org'].includes(u.hostname)) {
      const m = u.pathname.match(/^\/(?:abs|pdf|html)\/((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?\/\d{7}))(?:v\d+)?(?:\.pdf)?\/?$/);
      if (m) return m[1];
    }
    if (['doi.org', 'www.doi.org', 'dx.doi.org'].includes(u.hostname)) {
      const m = u.pathname.match(/^\/10\.48550\/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?$/i);
      if (m) return m[1];
    }
  } catch {}
  return null;
}

// Fetch metadata for a single arXiv paper via the Atom API.
// Returns { title, published, summary } or null on failure.
async function fetchArxivMetadata(arxivId) {
  try {
    const res = await fetch(
      `https://export.arxiv.org/api/query?id_list=${arxivId}&max_results=1`,
      { headers: { 'User-Agent': 'AI-Post-Transformers-Admin/1.0' } }
    );
    if (!res.ok) return null;
    const xml = await res.text();

    // Parse title — strip newlines and collapse whitespace
    const titleMatch = xml.match(/<entry>[\s\S]*?<title>([\s\S]*?)<\/title>/);
    const title = titleMatch
      ? titleMatch[1].replace(/\s+/g, ' ').trim()
      : null;

    // Parse published date
    const pubMatch = xml.match(/<entry>[\s\S]*?<published>([\s\S]*?)<\/published>/);
    const published = pubMatch ? pubMatch[1].trim() : null;

    // Parse summary/abstract — strip newlines, collapse whitespace
    const sumMatch = xml.match(/<summary>([\s\S]*?)<\/summary>/);
    const summary = sumMatch
      ? sumMatch[1].replace(/\s+/g, ' ').trim()
      : null;

    if (!title) return null;
    return { title, published, summary };
  } catch (e) {
    return null;
  }
}

// Enrich a single submission record with metadata for each URL.
// Writes the enriched record back to R2. Safe to call multiple times.
async function enrichSubmissionMetadata(key, env) {
  try {
    const obj = await env.ADMIN_BUCKET.get(key);
    if (!obj) return;
    const sub = await obj.json();
    const urls = sub.urls || [];
    if (urls.length === 0) return;

    const metadata = sub.metadata || {};
    let changed = false;

    for (const url of urls) {
      // Skip URLs already enriched (done or unsupported)
      if (metadata[url] && metadata[url].enrichment_status !== 'pending') continue;

      const arxivId = extractArxivId(url);
      if (!arxivId) {
        // Non-arXiv URL — mark as unsupported with URL as fallback title
        metadata[url] = { enrichment_status: 'unsupported' };
        changed = true;
        continue;
      }

      const result = await fetchArxivMetadata(arxivId);
      if (result) {
        metadata[url] = {
          title: result.title,
          published: result.published,
          summary: result.summary,
          arxiv_id: arxivId,
          enrichment_status: 'done',
        };
      } else {
        metadata[url] = { enrichment_status: 'failed', arxiv_id: arxivId };
      }
      changed = true;
    }

    if (changed) {
      sub.metadata = metadata;
      await env.ADMIN_BUCKET.put(key, JSON.stringify(sub));
    }
  } catch (e) {
    // Enrichment is best-effort; don't propagate errors
  }
}

// Submission lifecycle statuses:
//   submitted            — URLs received, awaiting generation pickup
//   generation_claimed   — a worker has claimed this submission
//   generation_running   — gen-podcast.py is actively generating
//   draft_generated      — draft produced, awaiting review
//   generation_failed    — generation attempt failed
//   approved_for_publish — draft approved (maps to publish job)
//   published            — episode is live
//   rejected             — operator rejected the submission

const SUBMISSION_STATUSES = [
  'submitted',
  'generation_claimed',
  'generation_running',
  'draft_generated',
  'generation_failed',
  'approved_for_publish',
  'published',
  'rejected',
];

const BLOCKING_SUBMISSION_STATUSES = new Set([
  'submitted',
  'pending',
  'generation_claimed',
  'generation_running',
  'draft_generated',
  'approved_for_publish',
  'published',
]);

const SUBMISSION_STATUS_PRIORITY = {
  published: 70,
  approved_for_publish: 60,
  draft_generated: 50,
  generation_running: 40,
  generation_claimed: 35,
  submitted: 30,
  pending: 25,
  generation_failed: 20,
  rejected: 10,
};

function extractSsrnId(url) {
  const m = (url || '').match(/papers\.ssrn\.com\/sol3\/papers\.cfm\?(?:[^#]*&)?abstract_id=(\d+)/i);
  return m ? m[1] : null;
}

function normalizeSubmissionIdentity(url) {
  const raw = (url || '').trim();
  if (!raw) return null;

  const arxivId = extractArxivId(raw);
  if (arxivId) return `arxiv:${arxivId}`;

  const ssrnId = extractSsrnId(raw);
  if (ssrnId) return `ssrn:${ssrnId}`;

  try {
    const u = new URL(raw);
    if (['doi.org', 'www.doi.org', 'dx.doi.org'].includes(u.hostname)) {
      return `doi:${u.pathname.slice(1).toLowerCase()}`;
    }
    u.hash = '';
    if (u.searchParams && typeof u.searchParams.sort === 'function') {
      u.searchParams.sort();
    }
    return `url:${u.origin}${u.pathname}${u.search}`;
  } catch {
    return `url:${raw}`;
  }
}

function deriveSourceIdentities(urls) {
  return [...new Set((urls || [])
    .map(normalizeSubmissionIdentity)
    .filter(Boolean))].sort();
}

function submissionSourceIdentities(sub) {
  if (Array.isArray(sub.source_identities) && sub.source_identities.length > 0) {
    return [...new Set(sub.source_identities.filter(Boolean))].sort();
  }
  return deriveSourceIdentities(sub.urls || []);
}

function submissionIdentityKey(sub) {
  const ids = submissionSourceIdentities(sub);
  return ids.length > 0
    ? ids.join('||')
    : (sub.key || sub.draft_stem || sub.timestamp || JSON.stringify(sub.urls || []));
}

function submissionStatusRank(status) {
  return SUBMISSION_STATUS_PRIORITY[status] || 0;
}

function submissionTimestampValue(sub) {
  const raw = sub.updated_at || sub.timestamp || '';
  const ts = Date.parse(raw);
  return Number.isNaN(ts) ? 0 : ts;
}

function choosePreferredSubmission(a, b) {
  if (!a) return b;
  if (!b) return a;

  const rankA = submissionStatusRank(a.status);
  const rankB = submissionStatusRank(b.status);
  if (rankB !== rankA) return rankB > rankA ? b : a;

  const tsA = submissionTimestampValue(a);
  const tsB = submissionTimestampValue(b);
  if (tsB !== tsA) return tsB > tsA ? b : a;

  const aHasDraft = Boolean(a.draft_stem);
  const bHasDraft = Boolean(b.draft_stem);
  if (aHasDraft !== bHasDraft) return bHasDraft ? b : a;

  return (b.key || '') > (a.key || '') ? b : a;
}

function dedupeSubmissionsForUi(submissions) {
  const grouped = new Map();
  for (const sub of submissions || []) {
    const key = submissionIdentityKey(sub);
    grouped.set(key, choosePreferredSubmission(grouped.get(key), sub));
  }
  return [...grouped.values()].sort((a, b) => submissionTimestampValue(b) - submissionTimestampValue(a));
}

function summarizeExistingSubmission(sub) {
  return {
    key: sub.key || null,
    status: sub.status || 'submitted',
    title: displayTitle(sub),
    draft_stem: sub.draft_stem || null,
    claimed_by: sub.claimed_by || null,
    source_identities: submissionSourceIdentities(sub),
  };
}

async function listSubmissionRecords(env) {
  const list = await env.ADMIN_BUCKET.list({ prefix: 'submissions/' });

  // CF Workers free tier caps subrequests per invocation at 50.
  // Reading all submissions individually (~125 GETs) blows that
  // budget by itself, then publish_jobs + episodes pagination put
  // it way over and fetches start failing mid-render.
  // Cap the read at the most-recent N submissions — the active
  // (draft_generated / approved_for_publish) ones are always
  // near the top by timestamp, and old/published/rejected entries
  // are not needed for any render path that uses this list.
  // submission keys encode the timestamp so sorted-by-key DESC
  // = newest-first.
  const SUBMISSION_READ_CAP = 30;
  const sortedKeys = (list.objects || [])
    .map(o => o.key)
    .sort((a, b) => b.localeCompare(a))
    .slice(0, SUBMISSION_READ_CAP);

  const reads = await batchedMap(sortedKeys, async key => {
    try {
      const data = await env.ADMIN_BUCKET.get(key);
      if (!data) return null;
      const sub = await data.json();
      if (!sub.urls) return null;
      return [key, sub];
    } catch (_) {
      return null;
    }
  });

  const submissions = reads
    .filter(Boolean)
    .map(([key, sub]) => ({
      key,
      urls: sub.urls,
      instructions: sub.instructions || null,
      timestamp: sub.timestamp,
      status: sub.status || 'submitted',
      claimed_by: sub.claimed_by || null,
      error: sub.error || null,
      draft_stem: sub.draft_stem || null,
      metadata: sub.metadata || null,
      updated_at: sub.updated_at || sub.timestamp,
      source_identities: submissionSourceIdentities(sub),
      // Preserve private-scoping fields so downstream filters can
      // enforce the "never render private on public drafts" invariant.
      visibility: sub.visibility || null,
      owner: sub.owner || null,
    }));

  submissions.sort((a, b) => new Date(b.timestamp || b.updated_at || 0) - new Date(a.timestamp || a.updated_at || 0));
  return submissions;
}

function findBlockingSubmission(submissions, urls) {
  const wanted = new Set(deriveSourceIdentities(urls));
  if (wanted.size === 0) return null;

  let match = null;
  for (const sub of submissions || []) {
    if (!BLOCKING_SUBMISSION_STATUSES.has(sub.status || 'submitted')) continue;
    const overlap = submissionSourceIdentities(sub).some(id => wanted.has(id));
    if (!overlap) continue;
    match = choosePreferredSubmission(match, sub);
  }
  return match;
}

async function submitPapersPayload(body, env, ctx, adminId) {
  const { urls, instructions, visibility } = body || {};

  if (!urls || !Array.isArray(urls) || urls.length === 0) {
    return { error: 'No URLs provided' };
  }

  // Validate URLs
  const validUrlPattern = /^https?:\/\/.+/;
  for (const url of urls) {
    if (!validUrlPattern.test(url)) {
      return { error: `Invalid URL: ${url}` };
    }
  }

  // Private submissions are owner-scoped.  The owner is pinned to
  // the authenticated admin at submit time and cannot be changed
  // later — this is what enforces the "never public" invariant.
  const isPrivate = visibility === 'private';
  if (isPrivate && !adminId) {
    return { error: 'Private submissions require authentication' };
  }

  if (!isPrivate) {
    const object = await env.ADMIN_BUCKET.get('published-coverage.json');
    if (!object) return {error: 'Published-paper coverage is unavailable. Please retry shortly.', code: 'coverage_unavailable'};
    const index = await object.json();
    if (index.schema_version !== 1 || !index.papers || typeof index.papers !== 'object') {
      return {error: 'Published-paper coverage is unavailable. Please retry shortly.', code: 'coverage_unavailable'};
    }
    const covered = [];
    for (const identity of deriveSourceIdentities(urls)) {
      for (const episode of index.papers[identity] || []) {
        covered.push({...episode, source_identity: identity});
      }
    }
    if (covered.length) {
      return {success: false, code: 'already_covered', duplicate: true, count: 0,
        error: 'Already covered: ' + covered[0].title + ' — ' + covered[0].url,
        covered_episodes: covered};
    }
  }

  const submissions = (await listSubmissionRecords(env)).filter(sub => isPrivate
    ? sub.visibility === 'private' && sub.owner === adminId
    : sub.visibility !== 'private');
  const existing = findBlockingSubmission(submissions, urls);
  if (existing) {
    return {
      success: true,
      duplicate: true,
      count: 0,
      existing_submission: summarizeExistingSubmission(existing),
    };
  }

  const timestamp = new Date().toISOString();
  const key = `submissions/${timestamp.replace(/[:.]/g, '-')}.json`;

  // Initialize metadata with pending status for each URL
  const metadata = {};
  for (const url of urls) {
    metadata[url] = { enrichment_status: 'pending' };
  }

  const sourceIdentities = deriveSourceIdentities(urls);

  const submissionRecord = {
    urls,
    instructions: instructions || null,
    timestamp,
    status: 'submitted',
    metadata,
    source_identities: sourceIdentities,
    status_history: [{ status: 'submitted', at: timestamp }],
  };
  if (isPrivate) {
    submissionRecord.visibility = 'private';
    submissionRecord.owner = adminId;
  }

  await env.ADMIN_BUCKET.put(key, JSON.stringify(submissionRecord));

  // Fire-and-forget metadata enrichment via arXiv API
  if (ctx && ctx.waitUntil) {
    ctx.waitUntil(enrichSubmissionMetadata(key, env));
  }

  return {
    success: true,
    count: urls.length,
    key,
    source_identities: sourceIdentities,
  };
}

// Submit papers
async function submitPapers(request, env, ctx) {
  try {
    const body = await request.json();
    const identity = getAdminIdentity(request);
    // Owner MUST be the full email when available — the private
    // storage token is derived from the email via ownerToken(),
    // and the admin UI's private-podcasts page looks up episodes
    // under `private-episodes/{ownerToken(email)}/`. Passing the
    // local part would produce a mismatched token and hide the
    // episode from its own owner.
    const adminId = identity.email || body.adminId || 'admin';
    return await submitPapersPayload(body, env, ctx, adminId);
  } catch (error) {
    return { error: error.message };
  }
}


// Upload a PDF file and return its public R2 URL. The body is
// { filename, data_b64 } — base64-encoded PDF content, capped at
// ~15 MB to stay well within the Worker request limit.
async function uploadPdf(request, env) {
  try {
    const body = await request.json();
    const filename = body.filename || 'uploaded.pdf';
    const b64 = body.data_b64 || '';
    if (!b64) return { error: 'No PDF data provided' };

    // Decode base64. Atob is available in Workers.
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);

    if (bytes.length > 15 * 1024 * 1024) {
      return { error: 'PDF exceeds 15 MB limit' };
    }

    // Validate PDF magic bytes (%PDF-)
    if (bytes.length < 5 ||
        bytes[0] !== 0x25 || bytes[1] !== 0x50 ||
        bytes[2] !== 0x44 || bytes[3] !== 0x46 ||
        bytes[4] !== 0x2d) {
      return { error: 'File does not look like a PDF' };
    }

    // Sanitize filename: keep only alphanumerics, dash, underscore, dot.
    const safeName = (filename.replace(/[^A-Za-z0-9._-]/g, '_'))
      .replace(/_+/g, '_')
      .substring(0, 80) || 'upload.pdf';
    const ts = new Date().toISOString().replace(/[:.]/g, '-');
    const key = `uploaded-pdfs/${ts}-${safeName}`;
    await env.PODCAST_BUCKET.put(key, bytes, {
      httpMetadata: { contentType: 'application/pdf' },
    });

    return {
      success: true,
      url: `${PODCAST_DOMAIN}/${key}`,
      key,
      size: bytes.length,
    };
  } catch (error) {
    return { error: error.message };
  }
}

// Manual re-enrichment trigger for one or all submissions
async function triggerEnrichment(request, env, ctx) {
  try {
    const body = await request.json();
    const key = body.key; // optional — enrich a specific submission

    if (key) {
      // Enrich a single submission
      if (ctx && ctx.waitUntil) {
        ctx.waitUntil(enrichSubmissionMetadata(key, env));
      } else {
        await enrichSubmissionMetadata(key, env);
      }
      return { success: true, key };
    }

    // Enrich all submissions that have pending metadata
    const list = await env.ADMIN_BUCKET.list({ prefix: 'submissions/' });
    const promises = [];
    for (const obj of list.objects) {
      promises.push(enrichSubmissionMetadata(obj.key, env));
    }
    if (ctx && ctx.waitUntil) {
      ctx.waitUntil(Promise.all(promises));
    } else {
      await Promise.all(promises);
    }
    return { success: true, count: list.objects.length };
  } catch (error) {
    return { error: error.message };
  }
}

// Update submission status (used by generation worker)
async function updateSubmissionStatus(request, env) {
  try {
    const { key, status, claimed_by, error: errorMsg, draft_stem } = await request.json();

    if (!key || !status) {
      return { error: 'Missing key or status' };
    }
    if (!SUBMISSION_STATUSES.includes(status)) {
      return { error: `Invalid status: ${status}` };
    }

    const existing = await env.ADMIN_BUCKET.get(key);
    if (!existing) {
      return { error: `Submission not found: ${key}` };
    }

    const sub = await existing.json();
    const now = new Date().toISOString();
    const isGenerationRetry = sub.status === 'generation_failed'
      && status === 'submitted';

    sub.status = status;
    sub.updated_at = now;
    if (isGenerationRetry) {
      sub.error = null;
      sub.claimed_by = null;
      sub.claim_token = null;
      sub.lease_expires_at = null;
      sub.last_heartbeat_at = null;
      sub.retry_after = null;
      delete sub.draft_stem;
    }
    if (claimed_by) sub.claimed_by = claimed_by;
    if (errorMsg) sub.error = errorMsg;
    if (draft_stem) sub.draft_stem = draft_stem;

    const history = sub.status_history || [];
    history.push({ status, at: now, ...(claimed_by ? { by: claimed_by } : {}) });
    sub.status_history = history;

    await env.ADMIN_BUCKET.put(key, JSON.stringify(sub));
    return { success: true, key, status };
  } catch (error) {
    return { error: error.message };
  }
}

// Review draft (approve/reject)
async function resolveGeneratedDraftKey(env, key) {
  if (!key || !key.startsWith('submissions/')) return key;

  const object = await env.ADMIN_BUCKET.get(key);
  if (!object) {
    throw new Error(`Submission not found: ${key}`);
  }
  const submission = await object.json();
  const draftStem = submission.draft_stem;
  if (!draftStem) {
    throw new Error(`Submission has no generated draft: ${key}`);
  }
  return draftStem.endsWith('.mp3') ? draftStem : `${draftStem}.mp3`;
}

async function reviewDraft(request, env) {
  try {
    const body = await request.json();
    const {
      key,
      action,
      reason,
      jobId,
      leaseSeconds,
    } = body;
    const ts = Date.now();
    // Server-derived identity takes precedence over client-supplied values
    const serverIdentity = getAdminIdentity(request);
    const effectiveAdminId = serverIdentity.email ? serverIdentity.id : (body.adminId || 'admin');
    const effectiveAdminName = body.adminName || effectiveAdminId;
    // Use the full email as the owner for private-scoped records.
    // ownerToken() hashes the email into the R2 storage prefix
    // (private-episodes/{token}/...). If we hash the local part
    // instead, the token will not match what /private-podcasts
    // derives from CF Access identity, making the episode invisible
    // to its own owner.
    const effectiveAdminEmail = serverIdentity.email || body.adminEmail || effectiveAdminId;

    // Write review (append-only, race-free)
    const reviewTarget = key || jobId || 'unknown';
    const reviewKey = `reviews/${reviewTarget.replace(/\//g, '_')}/${ts}.json`;
    await env.ADMIN_BUCKET.put(reviewKey, JSON.stringify({
      key: key || null,
      job_id: jobId || null,
      action,
      reason: reason || '',
      admin_id: effectiveAdminId,
      admin_name: effectiveAdminName,
      timestamp: new Date().toISOString(),
    }));
    
    if (action === 'approve' || action === 'approve_for_publish') {
      if (!key) {
        return { error: 'Missing draft key' };
      }
      const draftKey = await resolveGeneratedDraftKey(env, key);
      const job = await createOrUpdatePublishJob(env, {
        key: draftKey,
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
      });
      // Advance linked submissions so they leave draft_generated and
      // stop resurfacing as draft cards on the Drafts page.
      await advanceLinkedSubmissions(env, draftKey, 'approved_for_publish', {
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
      });
      return {
        success: true,
        action,
        key: draftKey,
        publish_job: job,
      };
    }

    if (action === 'claim_publish') {
      const job = await updatePublishJobClaim(env, {
        jobId,
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
        leaseSeconds,
      });
      return { success: true, action, publish_job: job };
    }

    if (action === 'release_publish_claim') {
      const job = await releasePublishJob(env, {
        jobId,
        adminId: effectiveAdminId,
        reason,
      });
      return { success: true, action, publish_job: job };
    }

    if (action === 'retry_publish') {
      const job = await retryPublishJob(env, {
        jobId,
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
      });
      return { success: true, action, publish_job: job };
    }

    if (action === 'refresh_job_status') {
      const job = await loadPublishJobById(env, jobId);
      return { success: true, action, publish_job: job };
    }

    if (action === 'save_private') {
      if (!key) {
        return { error: 'Missing draft key' };
      }
      const draftKey = await resolveGeneratedDraftKey(env, key);
      const job = await createOrUpdatePublishJob(env, {
        key: draftKey,
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
        visibility: 'private',
        owner: effectiveAdminEmail,
      });
      // Advance linked submissions to private_saved
      await advanceLinkedSubmissions(env, key, 'private_saved', {
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
      });
      return {
        success: true,
        action,
        key,
        publish_job: job,
      };
    }

    if (action === 'reject' || action === 'reject_episode') {
      const rejected = await rejectDrafts(env, {
        draftKey: key,
        reason,
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
        episodeKey: body.episode_key || null,
      });
      return {
        success: true,
        action,
        key,
        episode_key: rejected.episode_key || null,
        rejected_keys: rejected.rejected_keys,
        message: rejected.episode_key
          ? `Rejected all drafts for "${rejected.episode_key}"`
          : 'Draft rejected',
      };
    }

    if (action === 'regenerate_version') {
      if (!key) {
        return { error: 'Missing draft key for regeneration' };
      }
      // Load the original draft's metadata to carry URLs forward
      const manifestData = await env.ADMIN_BUCKET.get('manifest.json');
      let manifest = { drafts: [], conferences: {} };
      if (manifestData) manifest = await manifestData.json();

      const filename = key.split('/').pop();
      const baseName = filename.replace('.mp3', '');
      let episode = (manifest.drafts || []).find(ep => {
        if (ep.draft_key === key) return true;
        if (ep.filename === filename) return true;
        if (ep.basename === baseName) return true;
        return false;
      });

      // Fallback to sidecar JSON
      if (!episode) {
        try {
          const sidecarKey = key.replace(/\.mp3$/, '.json');
          const sidecarData = await env.PODCAST_BUCKET.get(sidecarKey);
          if (sidecarData) episode = await sidecarData.json();
        } catch (_) {}
      }

      const sourceUrls = episode?.source_urls || [];
      if (sourceUrls.length === 0) {
        return { error: 'No source URLs found for this draft — cannot regenerate' };
      }

      const episodeKey = episode?.episode_key || null;
      const episodeTitle = episode?.title || '';
      const focusText = body.focus_text || '';
      const currentRevision = episode?.revision || 1;
      const referenceEpisodes = Array.isArray(body.reference_episodes)
        ? body.reference_episodes
            .map(t => typeof t === 'string' ? t.trim() : '')
            .filter(t => t.length > 0)
        : [];

      // Build regeneration instructions
      let instructions = `Regenerate as revision ${currentRevision + 1} of: ${episodeTitle}`;
      if (focusText) {
        instructions += `\n\nOperator focus: ${focusText}`;
      }
      if (referenceEpisodes.length > 0) {
        instructions += `\n\nReference these prior episodes by title when they add useful context (never by number, never private content):`;
        for (const title of referenceEpisodes) {
          instructions += `\n- "${title}"`;
        }
      }
      instructions += '\n\nContext rule: only reference publicly published episodes, never private drafts or unreleased content.';

      // Create a new submission
      const now = new Date();
      const subKey = `submissions/${now.toISOString().replace(/[:.]/g, '-')}Z.json`;
      const submission = {
        urls: sourceUrls,
        instructions,
        timestamp: now.toISOString(),
        updated_at: now.toISOString(),
        status: 'submitted',
        status_history: [{ status: 'submitted', at: now.toISOString() }],
        metadata: {},
        parent_episode_key: episodeKey,
        parent_draft_key: key,
        parent_revision: currentRevision,
      };

      // Initialize metadata with pending enrichment for each URL
      for (const url of sourceUrls) {
        submission.metadata[url] = { enrichment_status: 'pending' };
      }

      await env.ADMIN_BUCKET.put(subKey, JSON.stringify(submission));

      return {
        success: true,
        action,
        key,
        submission_key: subKey,
        episode_key: episodeKey,
        new_revision: currentRevision + 1,
        message: `Created regeneration submission for revision ${currentRevision + 1}`,
      };
    }

    if (action === 'edit_draft') {
      if (!key) {
        return { error: 'Missing draft key' };
      }
      const newTitle = body.title;
      const newDescription = body.description;
      if (newTitle === undefined && newDescription === undefined) {
        return { error: 'Nothing to edit — provide title and/or description' };
      }

      // Update manifest entry
      const manifestData = await env.ADMIN_BUCKET.get('manifest.json');
      let manifest = { drafts: [], conferences: {} };
      if (manifestData) manifest = await manifestData.json();

      const filename = key.split('/').pop();
      const baseName = filename.replace('.mp3', '');
      let found = false;
      for (const ep of (manifest.drafts || [])) {
        if (ep.draft_key === key || ep.filename === filename || ep.basename === baseName) {
          if (newTitle !== undefined) ep.title = newTitle;
          if (newDescription !== undefined) ep.description = newDescription;
          ep.edited_at = new Date().toISOString();
          ep.edited_by = effectiveAdminName;
          found = true;
          break;
        }
      }

      if (found) {
        await env.ADMIN_BUCKET.put('manifest.json', JSON.stringify(manifest));
      }

      // Also update sidecar JSON if it exists
      try {
        const sidecarKey = key.replace(/\.mp3$/, '.json');
        const sidecarData = await env.PODCAST_BUCKET.get(sidecarKey);
        if (sidecarData) {
          const sidecar = await sidecarData.json();
          if (newTitle !== undefined) sidecar.title = newTitle;
          if (newDescription !== undefined) sidecar.description = newDescription;
          sidecar.edited_at = new Date().toISOString();
          sidecar.edited_by = effectiveAdminName;
          await env.PODCAST_BUCKET.put(sidecarKey, JSON.stringify(sidecar));
        }
      } catch (_) {
        // Sidecar update is best-effort
      }

      return {
        success: true,
        action,
        key,
        manifest_updated: found,
        message: 'Draft metadata updated',
      };
    }

    return { success: true, action, key };
  } catch (error) {
    return { error: error.message };
  }
}

async function handlePublishAPI(request, env) {
  try {
    if (request.method === 'GET') {
      const url = new URL(request.url);
      const jobId = url.searchParams.get('jobId');
      const draftKey = url.searchParams.get('draftKey');
      const job = jobId
        ? await loadPublishJobById(env, jobId)
        : await findLatestPublishJobForDraft(env, draftKey);
      return {
        success: true,
        action: 'get_publish_status',
        publish_job: summarizePublishJob(job),
      };
    }

    if (request.method !== 'POST') {
      return { error: 'Method not allowed' };
    }

    const body = await request.json();
    const action = body.action || 'get_publish_status';
    // Server-derived identity takes precedence over client-supplied values
    const publishIdentity = getAdminIdentity(request);
    const effectiveAdminId = publishIdentity.email ? publishIdentity.id : (body.adminId || 'admin');
    const effectiveAdminName = body.adminName || effectiveAdminId;

    if (action === 'get_publish_status' || action === 'refresh_job_status') {
      const job = body.jobId
        ? await loadPublishJobById(env, body.jobId)
        : await findLatestPublishJobForDraft(env, body.draftKey);
      return {
        success: true,
        action,
        publish_job: summarizePublishJob(job),
      };
    }

    if (action === 'claim_publish') {
      const job = await updatePublishJobClaim(env, {
        jobId: body.jobId,
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
        leaseSeconds: body.leaseSeconds,
      });
      return { success: true, action, publish_job: job };
    }

    if (action === 'release_publish_claim') {
      const job = await releasePublishJob(env, {
        jobId: body.jobId,
        adminId: effectiveAdminId,
        reason: body.reason,
      });
      return { success: true, action, publish_job: job };
    }

    if (action === 'retry_publish') {
      const job = await retryPublishJob(env, {
        jobId: body.jobId,
        adminId: effectiveAdminId,
        adminName: effectiveAdminName,
      });
      return { success: true, action, publish_job: job };
    }

    return { error: `Unsupported publish action: ${action}` };
  } catch (error) {
    return { error: error.message };
  }
}

function makePublishJobId(date = new Date()) {
  const pad = (value) => String(value).padStart(2, '0');
  return [
    'pub',
    date.getUTCFullYear(),
    pad(date.getUTCMonth() + 1),
    pad(date.getUTCDate()),
    pad(date.getUTCHours()) + pad(date.getUTCMinutes()) + pad(date.getUTCSeconds()),
  ].join('_');
}

function createPublishJobRecord({
  jobId,
  key,
  title,
  episodeId,
  approvedByAdminId,
  approvedByName,
  createdAt,
}) {
  const draftStem = key.replace(/\.(mp3|txt|json|srt|png)$/i, '');
  const progress = {};
  for (const step of PUBLISH_JOB_PROGRESS_STEPS) {
    progress[step] = 'pending';
  }
  return {
    job_id: jobId,
    episode_id: episodeId || null,
    draft_id: episodeId || null,
    draft_key: key,
    draft_stem: draftStem,
    title: displayTitle({ title, key, draft_stem: draftStem }),
    state: 'approved_for_publish',
    created_at: createdAt,
    updated_at: createdAt,
    approved_by_admin_id: approvedByAdminId,
    approved_by_name: approvedByName,
    claimed_by_admin_id: null,
    claimed_by_name: null,
    claimed_at: null,
    lease_expires_at: null,
    last_heartbeat_at: null,
    released_at: null,
    release_reason: null,
    requirements: {
      viz: true,
      cover: true,
      publish_site: true,
      verify: true,
    },
    progress,
    step_timestamps: {},
    artifacts: {
      audio_url: null,
      srt_url: null,
      page_url: null,
      viz_url: null,
      cover_url: null,
      thumb_url: null,
    },
    error: null,
    history: [{
      timestamp: createdAt,
      action: 'created',
      state: 'approved_for_publish',
    }],
  };
}

function appendPublishJobHistory(job, action, extra = {}) {
  job.history = job.history || [];
  job.history.push({
    timestamp: new Date().toISOString(),
    action,
    ...extra,
  });
}

async function savePublishJob(env, job) {
  const record = publishJobRecordForSave(job);
  record.updated_at = new Date().toISOString();
  const key = `publish-jobs/${record.job_id}.json`;
  await env.ADMIN_BUCKET.put(key, JSON.stringify(record));
  return summarizePublishJob(record);
}

function publishJobRecordForSave(job) {
  if (!job) {
    return job;
  }
  const { claimed_by, lease, ...record } = job;
  return record;
}

async function loadPublishJobById(env, jobId, { summarize = true } = {}) {
  if (!jobId) {
    throw new Error('Missing job ID');
  }
  const obj = await env.ADMIN_BUCKET.get(`publish-jobs/${jobId}.json`);
  if (!obj) {
    throw new Error(`Publish job not found: ${jobId}`);
  }
  const job = await obj.json();
  return summarize ? summarizePublishJob(job) : job;
}

async function listPublishJobs(env) {
  const listed = await env.ADMIN_BUCKET.list({ prefix: 'publish-jobs/' });
  // Batched parallel reads (6 at a time) to stay under the Worker
  // simultaneous-connections cap.
  const parsed = await batchedMap(listed.objects, async obj => {
    const r = await env.ADMIN_BUCKET.get(obj.key);
    return r ? await r.json() : null;
  });
  return parsed.filter(Boolean).map(summarizePublishJob);
}

async function findLatestPublishJobForDraft(env, draftKey, { summarize = true } = {}) {
  if (!draftKey) {
    return null;
  }
  const listed = await env.ADMIN_BUCKET.list({ prefix: 'publish-jobs/' });
  const jobsAll = await batchedMap(listed.objects, async obj => {
    const r = await env.ADMIN_BUCKET.get(obj.key);
    return r ? await r.json() : null;
  });
  const jobs = jobsAll.filter(Boolean);
  let latest = null;
  for (const job of jobs) {
    if (job.draft_key !== draftKey) continue;
    if (!latest || (job.created_at || '') > (latest.created_at || '')) {
      latest = job;
    }
  }

  return summarize ? summarizePublishJob(latest) : latest;
}

function summarizePublishJob(job) {
  if (!job) {
    return null;
  }
  const claimedByAdminId = job.claimed_by_admin_id || null;
  const claimedByName = job.claimed_by_name || null;
  const leaseExpiresAt = job.lease_expires_at || null;
  const lastHeartbeatAt = job.last_heartbeat_at || null;
  const leaseActive = !!(leaseExpiresAt && new Date(leaseExpiresAt) > new Date());
  return {
    ...job,
    claimed_by: claimedByAdminId ? {
      admin_id: claimedByAdminId,
      name: claimedByName || claimedByAdminId,
    } : null,
    lease: {
      active: leaseActive,
      claimed_at: job.claimed_at || null,
      lease_expires_at: leaseExpiresAt,
      last_heartbeat_at: lastHeartbeatAt,
    },
  };
}

async function loadDraftManifest(env) {
  const manifestData = await env.ADMIN_BUCKET.get('manifest.json');
  if (!manifestData) {
    return { drafts: [], conferences: {} };
  }
  const manifest = await manifestData.json();
  manifest.drafts = Array.isArray(manifest.drafts) ? manifest.drafts : [];
  return manifest;
}

async function saveDraftManifest(env, manifest) {
  await env.ADMIN_BUCKET.put('manifest.json', JSON.stringify(manifest));
  return manifest;
}

function draftMatchesKey(draft, draftKey) {
  if (!draftKey || !draft) return false;
  const filename = draftKey.split('/').pop();
  const basename = filename.replace(/\.mp3$/, '');
  return draft.draft_key === draftKey
    || draft.filename === filename
    || draft.basename === basename
    || basename === `ep${draft.id}`;
}

async function findManifestDraft(env, draftKey) {
  const manifest = await loadDraftManifest(env);
  return manifest.drafts.find((draft) => draftMatchesKey(draft, draftKey)) || null;
}

async function loadDraftSidecar(env, draftKey) {
  if (!draftKey) return null;
  const sidecarKey = draftKey.replace(/\.mp3$/, '.json');
  const sidecarData = await env.PODCAST_BUCKET.get(sidecarKey);
  if (!sidecarData) return null;
  try {
    return await sidecarData.json();
  } catch (_) {
    return null;
  }
}

async function rejectDrafts(env, {
  draftKey,
  reason,
  adminId,
  adminName,
  episodeKey,
}) {
  if (!draftKey) {
    throw new Error('Missing draft key');
  }

  const manifest = await loadDraftManifest(env);
  const now = new Date().toISOString();
  const seed = manifest.drafts.find((draft) => draftMatchesKey(draft, draftKey)) || null;
  const effectiveEpisodeKey = episodeKey || seed?.episode_key || null;

  let matchedDrafts = manifest.drafts.filter((draft) => {
    if (effectiveEpisodeKey) {
      return draft.episode_key === effectiveEpisodeKey;
    }
    return draftMatchesKey(draft, draftKey);
  });

  if (matchedDrafts.length === 0) {
    const filename = draftKey.split('/').pop();
    const basename = filename.replace(/\.mp3$/, '');
    const sidecar = await loadDraftSidecar(env, draftKey);
    const synthetic = {
      draft_key: draftKey,
      filename,
      basename,
      title: sidecar?.title || null,
      description: sidecar?.description || '',
      episode_key: episodeKey || sidecar?.episode_key || null,
      id: sidecar?.episode_id || null,
    };
    manifest.drafts.push(synthetic);
    matchedDrafts = [synthetic];
  }

  const rejectedKeys = [];
  manifest.drafts = manifest.drafts.map((draft) => {
    const matched = matchedDrafts.includes(draft);
    if (!matched) {
      return draft;
    }
    if (draft.draft_key) {
      rejectedKeys.push(draft.draft_key);
    }
    return {
      ...draft,
      revision_state: 'rejected',
      rejected_at: now,
      rejected_reason: reason || '',
      rejected_by_admin_id: adminId,
      rejected_by_name: adminName,
    };
  });
  await saveDraftManifest(env, manifest);

  const publishJobs = await env.ADMIN_BUCKET.list({ prefix: 'publish-jobs/' });
  for (const obj of publishJobs.objects) {
    const current = await env.ADMIN_BUCKET.get(obj.key);
    if (!current) continue;
    const job = await current.json();
    if (!rejectedKeys.includes(job.draft_key)) continue;
    if (job.state === 'publish_completed') continue;
    job.state = 'publish_rejected';
    job.claimed_by_admin_id = null;
    job.claimed_by_name = null;
    job.claimed_at = null;
    job.lease_expires_at = null;
    job.last_heartbeat_at = null;
    job.released_at = now;
    job.release_reason = reason || 'Rejected in admin UI';
    job.error = {
      step: 'review',
      message: reason || 'Draft rejected',
    };
    appendPublishJobHistory(job, 'rejected', {
      admin_id: adminId,
      admin_name: adminName,
      reason: reason || '',
    });
    await savePublishJob(env, job);
  }

  const submissions = await env.ADMIN_BUCKET.list({ prefix: 'submissions/' });
  for (const obj of submissions.objects) {
    const current = await env.ADMIN_BUCKET.get(obj.key);
    if (!current) continue;
    const submission = await current.json();

    // Match by draft_stem → draft MP3 in rejectedKeys
    const draftStem = submission.draft_stem;
    let matched = false;
    if (draftStem) {
      const draftMp3 = `${draftStem}.mp3`;
      matched = rejectedKeys.includes(draftMp3);
    }
    // Fallback: match by submission key when the draftKey passed to
    // reject was the submission key itself (happens when draft_stem
    // is missing and the UI uses the submission key as the card key).
    if (!matched && draftKey.startsWith('submissions/')) {
      matched = obj.key === draftKey;
    }
    if (!matched) continue;

    submission.status = 'rejected';
    submission.rejection_reason = reason || '';
    submission.rejected_by = adminId;
    submission.rejected_by_name = adminName;
    submission.updated_at = now;
    submission.status_history = Array.isArray(submission.status_history)
      ? submission.status_history : [];
    submission.status_history.push({
      status: 'rejected',
      at: now,
      by: adminId,
      reason: reason || '',
    });
    await env.ADMIN_BUCKET.put(obj.key, JSON.stringify(submission));

    // Delete the draft sidecar files from PODCAST_BUCKET so they're
    // not accessible and don't cause storage/bandwidth waste. The
    // submission record itself is kept for audit trail.
    if (submission.draft_stem) {
      const suffixes = ['.mp3', '.json', '.srt', '.png', '.txt'];
      for (const suffix of suffixes) {
        const sidecardKey = `${submission.draft_stem}${suffix}`;
        try {
          await env.PODCAST_BUCKET.delete(sidecardKey);
        } catch (_) {
          // Ignore errors for missing files — they may have been
          // deleted already or never existed
        }
      }
    }
  }

  return {
    episode_key: effectiveEpisodeKey,
    rejected_keys: rejectedKeys,
  };
}

// Advance linked submissions whose draft_stem matches the given draft key
// to the specified target status.  This keeps submission records in sync
// with the publish lifecycle so stale submissions don't resurface as
// draft cards on the Drafts page.
async function advanceLinkedSubmissions(env, draftKey, targetStatus, { adminId, adminName } = {}) {
  const submissions = await env.ADMIN_BUCKET.list({ prefix: 'submissions/' });
  const now = new Date().toISOString();
  const advanced = [];

  for (const obj of submissions.objects) {
    const current = await env.ADMIN_BUCKET.get(obj.key);
    if (!current) continue;
    let submission;
    try {
      submission = await current.json();
    } catch (_) {
      continue;
    }

    // Match by draft_stem → draft MP3 key
    const draftStem = submission.draft_stem;
    if (!draftStem) continue;
    const draftMp3 = `${draftStem}.mp3`;
    if (draftMp3 !== draftKey) continue;

    // Only advance forward — don't regress already-published submissions.
    const STATUS_ORDER = [
      'submitted', 'generation_claimed', 'generation_running',
      'draft_generated', 'approved_for_publish', 'published',
    ];
    const currentIdx = STATUS_ORDER.indexOf(submission.status);
    const targetIdx = STATUS_ORDER.indexOf(targetStatus);
    if (currentIdx >= targetIdx) continue;

    submission.status = targetStatus;
    submission.updated_at = now;
    submission.status_history = Array.isArray(submission.status_history)
      ? submission.status_history : [];
    submission.status_history.push({
      status: targetStatus,
      at: now,
      ...(adminId ? { by: adminId } : {}),
    });
    await env.ADMIN_BUCKET.put(obj.key, JSON.stringify(submission));
    advanced.push(obj.key);
  }
  return advanced;
}

async function createOrUpdatePublishJob(env, { key, adminId, adminName,
  visibility = 'public', owner = null }) {
  const now = new Date().toISOString();
  const existing = await findLatestPublishJobForDraft(env, key, { summarize: false });
  if (existing?.visibility === 'private' && visibility === 'public') {
    throw new Error('Private podcasts must be regenerated for public publication');
  }

  if (existing && ['publish_claimed', 'publish_running', 'publish_completed'].includes(existing.state)) {
    if ((existing.visibility || 'public') !== visibility) {
      throw new Error('An active publish job cannot change visibility');
    }
    return existing;
  }

  if (existing) {
    existing.visibility = visibility;
    existing.owner = owner;
    existing.paper_mcp_requested = visibility === 'public';
    existing.state = 'approved_for_publish';
    existing.approved_by_admin_id = adminId;
    existing.approved_by_name = adminName;
    existing.claimed_by_admin_id = null;
    existing.claimed_by_name = null;
    existing.claimed_at = null;
    existing.lease_expires_at = null;
    existing.last_heartbeat_at = null;
    existing.released_at = null;
    existing.release_reason = null;
    existing.error = null;
    for (const [step, status] of Object.entries(existing.progress || {})) {
      if (status === 'failed') {
        existing.progress[step] = 'pending';
      }
    }
    appendPublishJobHistory(existing, 'reapproved', {
      admin_id: adminId,
      admin_name: adminName,
    });
    return await savePublishJob(env, existing);
  }

  const draft = await findManifestDraft(env, key);
  const job = createPublishJobRecord({
    jobId: makePublishJobId(),
    key,
    title: draft?.title,
    episodeId: draft?.id || null,
    approvedByAdminId: adminId,
    approvedByName: adminName,
    createdAt: now,
  });
  job.visibility = visibility;
  job.owner = owner;
  job.paper_mcp_requested = visibility === 'public';
  appendPublishJobHistory(job, 'approved_for_publish', {
    admin_id: adminId,
    admin_name: adminName,
  });
  return await savePublishJob(env, job);
}

async function updatePublishJobClaim(env, { jobId, adminId, adminName, leaseSeconds }) {
  const job = await loadPublishJobById(env, jobId);
  const now = new Date();
  const activeLease = job.lease_expires_at && new Date(job.lease_expires_at) > now;
  if (activeLease && job.claimed_by_admin_id && job.claimed_by_admin_id !== adminId) {
    throw new Error(`Job already claimed by ${job.claimed_by_admin_id}`);
  }
  const seconds = Number(leaseSeconds || 900);
  job.state = 'publish_claimed';
  job.claimed_by_admin_id = adminId;
  job.claimed_by_name = adminName;
  job.claimed_at = now.toISOString();
  job.last_heartbeat_at = now.toISOString();
  job.lease_expires_at = new Date(now.getTime() + seconds * 1000).toISOString();
  appendPublishJobHistory(job, 'claimed', {
    admin_id: adminId,
    admin_name: adminName,
  });
  return await savePublishJob(env, job);
}

async function releasePublishJob(env, { jobId, adminId, reason }) {
  const job = await loadPublishJobById(env, jobId);
  if (job.claimed_by_admin_id && job.claimed_by_admin_id !== adminId) {
    throw new Error(`Job claimed by ${job.claimed_by_admin_id}`);
  }
  job.state = 'publish_released';
  job.claimed_by_admin_id = null;
  job.claimed_by_name = null;
  job.claimed_at = null;
  job.last_heartbeat_at = null;
  job.lease_expires_at = null;
  job.released_at = new Date().toISOString();
  job.release_reason = reason || '';
  appendPublishJobHistory(job, 'released', {
    admin_id: adminId,
    reason: reason || '',
  });
  return await savePublishJob(env, job);
}

async function retryPublishJob(env, { jobId, adminId, adminName }) {
  const job = await loadPublishJobById(env, jobId);
  job.state = 'approved_for_publish';
  job.error = null;
  job.claimed_by_admin_id = null;
  job.claimed_by_name = null;
  job.claimed_at = null;
  job.last_heartbeat_at = null;
  job.lease_expires_at = null;
  for (const step of PUBLISH_JOB_PROGRESS_STEPS) {
    if ((job.progress || {})[step] === 'failed') {
      job.progress[step] = 'pending';
    }
  }
  appendPublishJobHistory(job, 'retry_requested', {
    admin_id: adminId,
    admin_name: adminName,
  });
  return await savePublishJob(env, job);
}

// Queue podcast generation
async function generatePodcast(request, env, ctx) {
  try {
    const body = await request.json();

    if (body && Array.isArray(body.urls) && body.urls.length > 0) {
      return await submitPapersPayload(body, env, ctx);
    }

    const { paperId } = body || {};

    if (!paperId) {
      return { error: 'Missing paper ID or URLs' };
    }

    const timestamp = new Date().toISOString();
    const actionKey = `actions/generate-${timestamp.replace(/[:.]/g, '-')}.json`;

    await env.ADMIN_BUCKET.put(actionKey, JSON.stringify({
      type: 'generate',
      paperId,
      timestamp,
      status: 'queued'
    }));

    return { success: true, paperId };
  } catch (error) {
    return { error: error.message };
  }
}
