// Sync queue modal shown on the home page: lists pending changes and flushes them.
const queue = require('../../utils/queue');
const sync = require('../../utils/sync');

Component({
  options: { styleIsolation: 'apply-shared' },

  properties: {
    show: { type: Boolean, value: false },
  },

  data: { items: [], syncing: false, result: null, progress: null, progressPct: 0 },

  observers: {
    show(visible) {
      if (!visible) return;
      this.setData({ result: null, progress: null, progressPct: 0 });
      this.refresh();
      if (queue.pending().length) this.doSync();
    },
  },

  methods: {
    refresh() {
      this.setData({ items: queue.readQueue() });
    },

    async doSync() {
      if (this.data.syncing) return;
      this.setData({ syncing: true, result: null, progress: null, progressPct: 0 });
      try {
        const result = await sync.flush({
          onProgress: (progress) => this.setData({
            progress,
            progressPct: progress.total
              ? Math.round(((progress.synced + progress.failed) / progress.total) * 100)
              : 0,
          }),
        });
        this.setData({ result, progressPct: 100 });
        this.triggerEvent('synced', result);
      } catch (err) {
        this.setData({
          result: { synced: 0, failed: 0, remaining: queue.pending().length, networkHeld: true },
        });
      } finally {
        this.setData({ syncing: false });
        this.refresh();
      }
    },

    close() {
      if (this.data.syncing) return;
      this.triggerEvent('close');
    },

    noop() {},
  },
});
