// Numeric dotted-version comparison used by the runtime forced-update gate.
// Numeric per segment ('1.0.10' > '1.0.9'); missing segments count as 0.
function parseVersion(value) {
  return String(value == null ? '' : value)
    .trim()
    .replace(/^v/i, '')
    .split('.')
    .map((segment) => {
      const parsed = parseInt(segment, 10);
      return Number.isFinite(parsed) ? parsed : 0;
    });
}

function compareVersions(left, right) {
  const a = parseVersion(left);
  const b = parseVersion(right);
  const length = Math.max(a.length, b.length);
  for (let index = 0; index < length; index += 1) {
    const x = a[index] || 0;
    const y = b[index] || 0;
    if (x !== y) return x > y ? 1 : -1;
  }
  return 0;
}

// True only when `minimum` is configured and `current` is strictly below it.
function isVersionBelow(current, minimum) {
  const min = String(minimum == null ? '' : minimum).trim();
  if (!min) return false;
  return compareVersions(current, min) < 0;
}

module.exports = { compareVersions, isVersionBelow };
