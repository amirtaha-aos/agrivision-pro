import {saveFieldEntries} from './preferences';

test('a survey that exceeds quota cannot leave a mixed home, boundary and plan', () => {
  const old = {'agrivision-boundary':'old field', 'agrivision-survey':'old plan'};
  saveFieldEntries(old);
  const write = Storage.prototype.setItem;
  const mock = jest.spyOn(Storage.prototype,'setItem').mockImplementation(function(key,value) {
    if (value === 'large plan') throw new DOMException('Storage full', 'QuotaExceededError');
    write.call(this, key, value);
  });
  try {
    expect(() => saveFieldEntries({'agrivision-boundary':'new field', 'agrivision-home':'new station',
      'agrivision-survey':'large plan'})).toThrow('Storage full');
    expect(localStorage.getItem('agrivision-home')).toBeNull();
    for (const [key, value] of Object.entries(old)) expect(localStorage.getItem(key)).toBe(value);
    saveFieldEntries({'agrivision-boundary':'new field','agrivision-home':'new station','agrivision-survey':null});
    expect(localStorage.getItem('agrivision-survey')).toBeNull();
    expect(localStorage.getItem('agrivision-home')).toBe('new station');
  } finally {
    mock.mockRestore();
    localStorage.clear();
  }
});
