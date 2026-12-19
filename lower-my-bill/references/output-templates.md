# Output templates

Fill in the brackets. Never leave a bracket in the answer. Delete any line
that doesn't apply. Never point to a section that isn't there. Use plain words
and short sentences. Never put a private number from Rule 2 in any of these.

## Recommendation

```
**[Stay / Negotiate / Switch / Change your plan].** [Reason, one or two sentences.]

[If the bill shows trouble: the shutoff or past-due line goes above this one.]

**What you pay now** ([bill type], [provider])

| Charge | Per month | Note |
|---|---|---|
| [charge] | $[x] | [optional, went up (only if the bill shows the old price), or blank] |
| **Monthly total** | **$[x]** | [how you worked it out, if the bill isn't monthly] |

One-time, past-due, or device payments, not in the monthly total: [each line and amount]
Promotion ends: [date, or "not on the bill"]
Contract: [terms, or "not on the bill"]

**First-year cost**

| | Stay | [Best option] |
|---|---|---|
| Charges over 12 months | $[x] ([months] x $[x][, then [months] x $[x]]) | $[x] ([months] x $[x][, then [months] x $[x]]) |
| One-time fees | $[x] | $[x] |
| Cost to switch | none | [$[x], "none known" if you list no cost questions, or "not priced, see the questions below" if you do] |
| Credits | -$[x] | -$[x] |
| **Total** | **$[x]** | **$[x, or "incomplete: price after [date] not found"]** |

[With only one option to price, drop the second column.]
[Required when you compare two offers: what's different, how long the price lasts, the price after, and what the quote leaves out, taxes and fees included.]
[Switch costs you couldn't price, as questions to ask.]
[Required when switching saves $0 to $60 in the first year: "Switching would save about $[x] in the first year, so it may not be worth the effort."]
[Required when switching saves $60 or more and the user hasn't said they'd leave: "Switching would save about $[x] in the first year. If you'd really leave, tell me, because that changes my answer."]
[Required when switching costs more: "Switching would cost about $[x] more in the first year."]
[Required for "switch", except an electricity or gas supplier: "Keep [current provider] on, and keep paying it, until the new service works."]
[Required for "switch" to an electricity or gas supplier: "Don't cancel with [utility]. It still delivers your power, so keep paying it for delivery."]
[Only for "switch", when the walk-away rule allows a number, and never for a utility: "If you'd rather stay, ask [current provider] to beat $[walk-away] a month[, with equipment included]. Above that, switching costs you less."]
[Required on a mobile bill when you compare another carrier: "If you ever switch: you can lose your phone number if you cancel first, so move the number before the old line ends. Keep the old service on until the new one works. Ask about a credit check, and check that your phone is unlocked."]

**Prices I checked**

| Offer | Price | Status | Source and date |
|---|---|---|---|
| [offer] | $[x] | Confirmed | [link or "your pasted quote"], [date] |
| [offer] | $[x] | Unconfirmed | [why] |

Searches: [list, or "none, I don't have web search here", or which ones failed]
[Only for electricity, gas, insurance, and subscriptions: "This skill is less proven on [bill type] bills than on internet and mobile, so double-check the numbers."]
```

## Call script

Use this for "negotiate" and "change your plan".

```
Before you call: have your bill open. Set aside about 30 minutes.
Goal: $[target] a month[, with equipment included, if the offer includes it][, for [how long], if the offer is shorter than a year]. [Only when the walk-away rule allows a number: Walk away above $[walk-away]. If switching saves under $60, write this in its place: Break-even price: $[walk-away]. At or below that, staying costs no more than [provider].]
[With a personal quote: Your quote is dated [date]. Check that it's still good before you call.]
[With a public price: I saw that price on [date]. Check it again if you call more than a week later.]

"Hi, I'm calling about my [service] bill. It's now $[monthly total] a month[, and my promotion ended on [date]]. I'd like to get that down."

[For "change your plan":]
"I'd like to [move to [plan] / return the [equipment] / drop [add-on] / pay yearly]. What would my new total be, and is there a fee to change?"
[If the bill prints the price or says there's no fee: "My bill says it's $[x] a month with no fee. Can you confirm that?"]

[For "negotiate", with a confirmed public price:]
"I see [provider] lists [plan] at $[x] a month for my area. What can you do to get close to that?"

[For "negotiate", with a personal quote the user holds:]
"I have a written quote from [provider] for $[x] a month. What can you do to get close to that?"

[For "negotiate", with no confirmed price:]
"What's the best price you have today for my plan, including any loyalty offers?"

[For electricity or gas, use this in place of the line above:]
"Which rate plan would cost the least for my usage? Do I qualify for any discount?"

[For insurance, use this in place of it:]
"What's the best price you have today for the same coverage I have now? Which discounts do I qualify for?"

[If a calling tool got the offer: "On [date], a caller acting for me was offered $[x] a month for [how long]. Can you confirm that?"]

[If you couldn't check this provider's own offers:]
"Do you have any new-customer or loyalty offers I can get?"

[Only if the user says they'd leave and switching saves $60 or more:]
"If we can't get there, I plan to switch."

If they say no: "Is there a supervisor or a loyalty team who can look at this?"

Before you say yes, ask:
- What's the total each month, with fees?
- How long does that price last, and what is it after?
- Does this start a new contract?
- [Does my speed or data change? For insurance: Do my coverage, limits, or deductibles change?]
- Can you send that to me in writing?

Write down the name, the date, and the confirmation number.
```

Set the target to the confirmed offer's monthly cost. It's an opening ask, so
tell the user the provider may not match it. With no confirmed
price, use the last promotional price if the bill shows one. Otherwise
leave the goal out. If the bill has no phone number, say to use the one on
the provider's website. Never guess a number.

## Switch script

```
[Except for an electricity or gas supplier:] Keep [current provider] on, and keep paying it, until the new service works.

1. Call or chat with [new provider]:
[With a public price:] "Your site lists [plan] at $[x] a month. I saw it on [date]. Can you confirm that price for my address?"
[With a personal quote the user holds:] "I have a quote for [plan] at $[x] a month, dated [date]. Can you confirm that price for my address?"

Before you say yes, ask:
- What's the total each month, with fees?
- How long does that price last, and what is it after?
- Is there a contract, a credit check, or a fee to leave?
- When does the service start?
- Can you send that to me in writing?

[For mobile, use this in place of step 2:]
2. Ask [new carrier] to move your phone number over. This usually closes the old line. Once calls and texts work, check with [current carrier] that the line is closed, and ask for the final bill.

[For every other service:]
2. Once the new service works, call [current provider]:
"I'd like to cancel my [service]. What's my last day, what's my final bill, and do I need to return any equipment?"
[For insurance, ask about a cancellation fee and a refund, not equipment.]

Get the cancellation and any equipment return in writing.
```

For insurance, the new policy must start before the old one ends.

**For an electricity or gas supplier, leave out the first line and step 2.** The utility still
delivers the power, so the user never cancels with it. They sign up with the
new supplier only. If they have another supplier now, tell them to ask it about
an exit fee first.

## Payment plan script

Open with the one line that matches the bill. Use the past-due amount alone.

```
[Shutoff notice:] "Hi, I got a notice that my [service] may be shut off on [date]. I can't pay the full $[x] today."
[Past due, with no notice:] "Hi, I have a past-due balance of $[x] on my [service] bill. I can't pay it all today."
[Insurance:] "Hi, I got a notice that my policy may be cancelled on [date] because of a missed payment. I can't pay the full $[x] today."

"What payment plans do you have? Will a plan keep my service on? Are there any assistance programs or lower rates I can apply for?"

Write down the name, the date, the plan, and the confirmation number. Ask for it in writing.
```

## Chat message

```
Hi. My [service] bill is now $[monthly total] a month[, and my promotion ended on [date]]. [Confirmed public price only: I see [provider] lists [plan] at $[x] for my area.] [Personal quote only: I have a written quote from [provider] for $[x] a month.] [One of: "What's the best price you can offer me on the same plan?" / for insurance, "What's the best price for the same coverage I have now?" / for a plan change, "I'd like to [the change]. What would my new total be?"] Please include fees, how long the price lasts, and whether it starts a new contract.
```

## Brief for another agent

Works with any agent that can call or chat. Tell the user it leaves out
private numbers on purpose, and that they decide whether to share them. The ZIP
code can go in. Write this as plain text they can paste.

For "switch", tell the user this brief only asks the current provider for a
better price. They use the switch script for the new provider.

```
Please contact [provider] about lowering my [service] bill.

What I pay now: $[monthly total] a month for [plan]. [Promotion ended [date].]
What I want: [$[target] a month or less for the same plan. / For insurance: a lower price for the same coverage I have now. / For a plan change: a quote to [the change], at $[x] a month if that price is confirmed.]
[Confirmed public price only: [provider] lists [plan] at $[x] a month for [how long], plus [one-time fees], checked [date]: [source].]
[Personal quote only: I hold a written quote from [provider] for [plan] at $[x] a month for [how long], plus [one-time fees], dated [date].]

Limits:
- Check with me before you accept anything.
- No new contract.
- No change to my plan, speed, data, or coverage unless I approve it.
- Don't cancel my service.
- Don't pay anything or add a payment method.
- Only use the prices in this message. Don't make up others.
- Don't say I'm leaving[ unless I tell you to].
- If they ask for an account number, PIN, one-time code, Social Security number, date of birth, card number, or security answer, stop and ask me.

When you're done, tell me the offer, the total with fees, how long it lasts, and who you spoke with. Ask them to send it in writing.
```

## Savings card

```
**Savings card. Keep this for your next bill.**
Provider and service: [current provider, or the new one after a switch]
Old price: $[x] a month, the full monthly total[, from the bill dated [date]][, with [old provider] after a switch]
Agreed price, the full monthly total with rentals and fees: fill in after the call
Starts: fill in after the call
Lasts until: fill in after the call
Confirmation number: fill in after the call
One-time charges or credits to expect: [known ones, or "ask on the call"]
When the next bill comes, drop it in with this card.
```

The card describes the service the user will have, so for a switch, name the
new provider. Fill in the agreed price only after the provider agrees to it. A quote isn't
an agreement.
