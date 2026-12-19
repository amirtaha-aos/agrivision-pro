// Some privacy modes disallow reading storage, even before the first write.
export function readPreference(key) {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

// The active theme, language and welcome state still live in React. Mission
// data uses explicit writes so a storage failure is visible to the operator.
export function savePreference(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Preferences will only last for the current page.
  }
}

// Restore the previous field if a later write fails, for example when a large
// survey exceeds the available quota after its boundary has been saved.
export function saveFieldEntries(entries) {
  const storage = window.localStorage;
  const previous = [];
  try {
    for (const [key, next] of Object.entries(entries)) {
      const current = storage.getItem(key);
      if (current === next) continue;
      if (next === null) storage.removeItem(key);
      else storage.setItem(key, next);
      previous.push([key, current]);
    }
  } catch (error) {
    for (const [key, original] of previous.reverse()) {
      if (original === null) storage.removeItem(key);
      else storage.setItem(key, original);
    }
    throw error;
  }
}
