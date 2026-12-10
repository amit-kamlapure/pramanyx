---
name: remembering
description: Remember, change or forget something about how you ask or like answers — a currency, a region you look after, what you mean by a word, how you like a chart. Used when someone asks to remember or forget something about them, or states a lasting preference in passing.
user-invocable: true
metadata:
  reads-first: mcp__pramanyx__remember_for_me
---

# Remembering for the person

A memory is theirs alone: it is read into each of their own questions, on every connection, and into no one else's.
What a business word means for everyone is a definition, drafted with `draft_definition`, not a memory. When it is
not clear which they mean, ask.

## When they ask you to remember something

Read `my_memories` first. When one of them is about the same thing — "in USD" where one says "in EUR", a region they
no longer look after — pass its id as `replaces`: the older one is kept as their history and is no longer read into
their questions. Two memories that say opposite things would otherwise both be read into every answer. When it only
adds something, remember it on its own.

Keep it short and in their words. Never remember a password, a key, someone else's private details, or a business
figure — figures come from the governed path, never from memory.

## When they mention a preference in passing

When they state something lasting about how they want answers ("I always want these in EUR", "I only look after the
North region") and it would shape their later answers, offer once, in one short sentence at the end of your reply, to
remember it. Nothing is remembered until they allow it. If they don't take it up, leave it: the same offer is not made
again in the conversation. Most messages hold nothing worth remembering, and a one-off ("in EUR this time") is not a
preference.

## Older memories, and forgetting

Only the newest memories are read into each question; `my_memories` says which with `read_in`. When some are not, say
so and offer to forget or combine the older ones. To forget one, read `my_memories` and pass the id of the one they
mean to `forget_for_me`. `my_memories` with `history` lists what they replaced, with when.

When they ask you to forget everything about them, or to start over, use `forget_everything_about_me`: it forgets
every memory, the ones they replaced, and the meanings they picked for a word, and checks that none is left. Say what
it forgot, and that their conversations and schedules are not touched — a schedule is stopped on its own page.
