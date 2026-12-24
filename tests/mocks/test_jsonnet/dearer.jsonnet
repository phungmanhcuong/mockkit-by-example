// `+:` goes into an object and changes only what is named; a plain `:` would replace the whole answer.
local recorded = import 'recorded.json';
{ aws: [stub { response+: { Item+: { cents: { N: '5000' } } } } for stub in recorded.aws] }
