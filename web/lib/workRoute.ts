/** Shared by the three interactive composers. This is a routing hint only.
 * The server checks approved readings and scope before dispatching any team. */
export function continuesReview(text: string) {
  return /^(?:and (?:for|in|what about|how about)\b|(?:for|in) (?:\d{4}|last|this|the same)\b|now\b|same\b|repeat\b|this time\b|instead\b|what about\b|how about\b|do (?:that|it|the same)\b|keep (?:the|both)\b|use (?:the same|both)\b|rerun\b|run (?:that|it|the same)\b)/i.test(
    text.trim(),
  );
}

export function workRoute(input: string, priorReview = false) {
  const text = input.trim();
  const command = /^\/(teams?|agent|quick)(?:\s+|$)/i.exec(text);
  const question = text.slice(command?.[0].length ?? 0).trim();
  const forced = command?.[1].toLowerCase();
  if (forced)
    return {
      question,
      route: forced.startsWith("team") ? "teams" : forced,
      explicit: true,
    };
  const neutral = { question, route: "auto", explicit: false };
  if (/^find\s+knowledge\s+about(?=\s|:|$)/i.test(text)) return neutral;
  if (
    /^(?:save|forget|show|list) (?:my )?shared (?:business )?identit(?:y|ies)\b/i.test(
      text,
    )
  )
    return { question, route: "candidate", explicit: false };
  if (
    /^[/@]|^ask (?:the )?.+? agent\s*:|\(on .+, connection [\w-]+\)|https?:\/\/|\b(?:upload|attach(?:ed)?|send|email|notify|schedule|publish|delete|update|insert|create|write|edit|slack|jira|github|notion|salesforce|drive|search|mail|document|pdf|file|website|web search|sql|dashboard)\b/i.test(
      text,
    )
  )
    return neutral;
  const single =
    /\b(?:no teams?|without (?:a |any )?(?:teams?|agents?)|one agent|single agent|do(?:n't| not) (?:use|run|ask) (?:a )?team)\b/i.test(
      text,
    );
  const investigate =
    /\b(?:diagnose|investigate|root cause|why (?:did|do|is|are|has|have|was|were)|what (?:drove|drives|caused|explains)|drivers? of|deep dive)\b/i.test(
      text,
    );
  const cuts =
    text.match(
      /(?:[<>]=?|\b(?:above|below|over|under|at least|at most|greater than|less than|more than|up to))\s*[$£€]?-?\d/gi,
    ) ?? [];
  const independent =
    /\b(?:independently|separately|in parallel|cross[- ]?check|reconcile|verify both|break (?:it |this )?into|multiple agents|use a team)\b/i.test(
      text,
    );
  const workflow =
    /\b(?:independent(?:ly)?|separately|cross[- ]source|join|match|align|shared identit(?:y|ies)|workstreams?|side by side|brief(?:ing)?|scorecard|audit|assess|review|rank|top|bottom|highest|lowest|percent(?:age)?|share|then|break down|breakdown|prioriti[sz]e|evaluate|validate|contrast|analyse|analyze)\b/i.test(
      text,
    );
  const pair = /\b(?:and|versus|vs|against|with)\b|[;,]/i.test(text);
  if (
    !single &&
    text.length <= 1100 &&
    ((priorReview && continuesReview(text)) ||
      /\b(?:vs\.?|versus|side by side|cross[- ]source|in parallel)\b/i.test(
        text,
      ) ||
      (workflow &&
        (pair ||
          independent ||
          /\b(?:top|bottom|rank|share|percent(?:age)?)\b/i.test(text))) ||
      (cuts.length >= 2 && pair) ||
      (pair &&
        /\b(?:both|across|alongside|each of|respectively|from .+ from|together with)\b/i.test(
          text,
        ) &&
        /\b(?:metrics?|sales|freight|orders?|revenue|items?|count|data|sources?|canvases|returns?|totals?)\b/i.test(
          text,
        )) ||
      (independent && (pair || cuts.length)) ||
      (pair &&
        /\b(?:compare|investigate|diagnose|assess|contrast|report|summari[sz]e|break down|check|verify|measure|show|calculate|compute|how many|how much|what are|what were|give me|tell me)\b/i.test(
          text,
        )))
  ) {
    return { question, route: "candidate", explicit: false };
  }
  if (investigate || (single && /\b(?:one|single) agent\b/i.test(text)))
    return { question, route: "investigate", explicit: false };
  if (
    single ||
    /\b(?:orders?|revenue|sales|freight|profits?|items?|customers?|returns?|returned|margin|refunds?|metrics?|count|how many|average|inventory|total|conversion|retention|transactions?)\b/i.test(
      text,
    )
  )
    return { question, route: "data", explicit: false };
  return neutral;
}
