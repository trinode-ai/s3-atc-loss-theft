/**
 * Trinode-AI Chart Manager (Chart.js 4)
 * Uses editorial forest / emerald / amber / terracotta / burgundy palette.
 */

window.TrinodeCharts = (function () {
  const registry = new Map();

  function palette() {
    const dark = document.documentElement.getAttribute('data-theme') === 'dark';
    return {
      forest: dark ? '#52B788' : '#1B4332',
      emerald: dark ? '#74C69D' : '#2D6A4F',
      amber: dark ? '#E9A84C' : '#C67A15',
      orange: dark ? '#E07A5F' : '#C85A32',
      terracotta: dark ? '#D9725B' : '#B5533C',
      burgundy: dark ? '#E56B7A' : '#7F1D1D',
      sand: dark ? '#8B9A90' : '#A49B85',
      text: dark ? '#C5CFC8' : '#4D5750',
      grid: dark ? 'rgba(255,255,255,0.08)' : 'rgba(27,67,50,0.08)',
      tooltipBg: dark ? '#18201C' : '#162B22',
    };
  }

  function destroyAll() {
    registry.forEach((chart) => {
      try { chart.destroy(); } catch (_) {}
    });
    registry.clear();
  }

  function destroy(canvasId) {
    const existing = registry.get(canvasId);
    if (existing) {
      try { existing.destroy(); } catch (_) {}
      registry.delete(canvasId);
    }
  }

  function create(canvasId, config) {
    if (typeof Chart === 'undefined') return null;
    const el = document.getElementById(canvasId);
    if (!el) return null;
    destroy(canvasId);
    const p = palette();
    const merged = {
      ...config,
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: { duration: 480, easing: 'easeOutQuart' },
        plugins: {
          legend: {
            labels: { color: p.text, font: { family: 'Inter, sans-serif', size: 12 }, boxWidth: 12 },
            ...(config.options?.plugins?.legend || {}),
          },
          tooltip: {
            backgroundColor: p.tooltipBg,
            titleColor: '#FBF8F3',
            bodyColor: '#E8E2D5',
            padding: 10,
            cornerRadius: 8,
            ...(config.options?.plugins?.tooltip || {}),
          },
          ...(config.options?.plugins || {}),
        },
        ...(config.options || {}),
      },
    };
    if (config.type !== 'doughnut' && config.type !== 'pie') {
      merged.options.scales = {
        x: {
          ticks: { color: p.text, font: { family: 'Inter, sans-serif', size: 11 } },
          grid: { color: p.grid },
          ...(config.options?.scales?.x || {}),
        },
        y: {
          ticks: { color: p.text, font: { family: 'Inter, sans-serif', size: 11 } },
          grid: { color: p.grid },
          ...(config.options?.scales?.y || {}),
        },
      };
    }
    const instance = new Chart(el, merged);
    registry.set(canvasId, instance);
    return instance;
  }

  return { palette, create, destroy, destroyAll };
})();
