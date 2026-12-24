// The day before each limit, the limit, and the day after. A new letter is one more line in `limits`.
local limits = [{ day: 3, letter: 1 }, { day: 14, letter: 2 }, { day: 30, letter: 3 }];
local before(i) = if i == 0 then null else limits[i - 1].letter;

{
  call: 'reminders.app:letter',
  cases: [
    {
      name: 'letter %d, %s' % [limits[i].letter, when.name],
      input: [limits[i].day + when.add],
      output: if when.add < 0 then before(i) else limits[i].letter,
    }
    for i in std.range(0, std.length(limits) - 1)
    for when in [{ name: 'a day too early', add: -1 }, { name: 'on the day', add: 0 }, { name: 'a day later', add: 1 }]
  ] + [
    { name: 'not late at all', input: [-5], output: null },
    { name: 'years later', input: [900], output: 3 },
  ],
}
