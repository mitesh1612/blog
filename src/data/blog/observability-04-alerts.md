---
title: "Alerts That Don't Make You Hate Your Phone: Practical Alerting for Backend Engineers"
description: "What deserves a page, why you should alert on symptoms instead of causes, how to turn an SLO into a burn-rate alert, and how to write runbooks and run on-call so the phone means something when it rings."
pubDatetime: 2026-12-30T00:00:00Z
author: Mitesh Shah
featured: true
draft: false
tags:
  - observability
  - Observability for Backend Engineers
  - backend
  - C#
  - ASP.NET Core
  - alerting
---

This is Part 4 of **Observability for Backend Engineers Who Don't Want Dashboard Theater**. [Part 1 covered logs](/blog/posts/observability-01-logs), [Part 2 covered metrics](/blog/posts/observability-02-metrics), and [Part 3 followed a slow order through a distributed trace](/blog/posts/observability-03-traces). Between them, you can see what your system is doing.

Now we need to decide when that is worth waking somebody up.

The order from Part 3 took 4.2 seconds. The payment provider timed out, the retry worked, and the customer got their order. Should someone get out of bed for that?

Probably not. Now suppose it's one in eleven checkouts, and it has been that way for fifty minutes. Different answer. Unfortunately, the alert says `PaymentTimeoutCount > 0`, so the phone rang for both.

## Table of contents

## The problem with most alerts

Nobody designs a bad alerting setup. It grows. An incident happens, the review asks "how could we have caught this sooner?", and somebody adds a rule. Repeat for three years. Rules get added after every incident and removed after none of them.

You end up with alerts that fall into a few familiar patterns:

- **The guessed threshold.** `CPU > 80%`. Why 80? It's a round number. The service ran at 85% for the whole of the last sale, and the only thing that noticed was the alert.
- **The "this happened once" alert.** `PaymentTimeoutCount > 0`. Payment providers time out. That's why you wrote the retry.
- **The postmortem souvenir.** Written to catch the exact failure from an incident two years ago. That failure was fixed, so the rule has never fired since. Nobody knows whether it still can.
- **The FYI.** Sent to a channel "for visibility." The channel has 400 unread messages.
- **The echo.** One rule, forty pods, forty notifications about the same broken database.

Each one looks reasonable on its own. Together they produce **alert fatigue**: so many notifications that the people receiving them stop treating any of them as urgent. From the SRE book: ["I can only react with a sense of urgency a few times a day before I become fatigued."](https://sre.google/sre-book/monitoring-distributed-systems/#tying-these-principles-together-nqsJfw) Hospitals [have the same problem with heart monitors](https://sre.google/sre-book/monitoring-distributed-systems/#id-a82udF8IBfx). Yours is a checkout API, so at least the stakes are lower. The hours are the same.

A little after 2 AM, three pages arrive: payment retries are up, a pod is at 90% CPU, and checkout is missing its latency target. That could be one incident described three ways, or two harmless graphs and one real problem. Only one of the three says anything about customers, and after a hundred false alarms, it's the one you read last.

Most teams deal with this by muting the alerts channel. That works right up until the alert that mattered goes to the muted channel too. Send far fewer alerts instead. People read the ones that are left.

## What an alert is for

An alert is a request for a human to do something. Most bad alerts are really a request for a human to _look_ at something, and looking is what dashboards are for.

Google's SRE book splits [useful monitoring output into three kinds](https://sre.google/sre-book/introduction/#monitoring-o8sQTGi1): alerts, where someone needs to act right now; tickets, where someone needs to act but it can wait a few days; and logging, which nobody reads until something else sends them there.

:::info[Words used in this post]
In this post, **alert** means anything a rule sends to a person, and it comes in two kinds. A **page** interrupts someone right now, usually on their phone. It's what Google's book calls an alert. A **ticket** waits in a queue for working hours. Dashboards and logs are where you go after one.
:::

For the order service, that looks like this:

| Output        | It means                                                  | Who gets it                                       | Example from the order service                       |
| ------------- | --------------------------------------------------------- | ------------------------------------------------- | ---------------------------------------------------- |
| **Page**      | A human must act now, or customers keep getting hurt      | The on-call engineer, on their phone              | Lots of checkouts failing or slow, right now         |
| **Ticket**    | A human must act, but the next working day is fine        | The owning team's backlog, with an owner and date | Checkouts a little worse than target, day after day  |
| **Dashboard** | Useful context during an investigation; nobody has to act | Whoever is investigating                          | Payment retry count, CPU, pod restarts, p99 by route |

That's the whole list. "Warning," "info," and "email the team, just so they know" aren't on it. If a notification doesn't need anyone to act, it's a dashboard panel with a ringtone.

### The page test

Before a rule is allowed to page anyone, put it through five questions. They're adapted from [the same SRE book chapter](https://sre.google/sre-book/monitoring-distributed-systems/#tying-these-principles-together-nqsJfw):

1. **Is anyone being hurt?** Customers now or soon, or the business in some other serious way, like losing money. Does the rule ever fire when nobody is affected, like during a test deployment or with traffic drained away?
2. **Is it urgent?** Will waiting until morning make it worse?
3. **Can the person paged do something?** Tonight, with the access they actually have?
4. **Does it need a human?** If the response is the same every time, it's a script waiting to be written.
5. **Is someone else already paged for this?** Then one of those pages is unnecessary.

![A flowchart titled "Should this alert page anyone?". A new alert rule goes through five questions in order. If nobody is being hurt, now or soon, it goes on a dashboard. If waiting until morning won't make it worse, it becomes a ticket. If the person paged can't do anything tonight, route it to someone who can or put it on a dashboard. If it doesn't need a human to decide, automate it. If someone is already paged for the same problem, delete it as a duplicate. Only a rule that gets through all five becomes a page, and it needs a runbook before it ships.](../../assets/images/PageTest.png)

Run your current alert list through this and see what survives. It's usually a short meeting.

:::quote
"If a page merely merits a robotic response, it shouldn't be a page." — [Google SRE book, Monitoring Distributed Systems](https://sre.google/sre-book/monitoring-distributed-systems/#tying-these-principles-together-nqsJfw)
:::

## Page on symptoms, not causes

A **symptom** is what users experience: checkouts failing, pages loading slowly, emails not arriving. A **cause** is a reason it might be happening: a payment provider timing out, a connection pool running dry, a bad deploy. [Google's SRE book](https://sre.google/sre-book/monitoring-distributed-systems/#symptoms-versus-causes-g0sEi4) builds its whole approach to monitoring around this split, and [Prometheus's alerting guidance](https://prometheus.io/docs/practices/alerting/) sums it up in one line: "keep alerting simple, alert on symptoms, have good consoles to allow pinpointing causes, and avoid having pages where there is nothing to do."

| Symptom (what customers feel)     | Possible causes (why it might be happening)                                                 |
| --------------------------------- | ------------------------------------------------------------------------------------------- |
| Checkouts are failing or slow     | Payment provider timeouts, database connection pool exhausted, a bad deploy, CPU throttling |
| Order confirmations arrive late   | Queue backlog, worker stuck in a crash loop, email provider rate limits                     |
| Customers can't see order history | Read replica lag, cache cluster down, an expired certificate on the database connection     |

There are three good reasons to page on the left column:

- **One symptom covers many causes,** including the ones you haven't thought of yet. A rule on bad checkouts catches the payment timeout, the bad deploy, and next year's surprise. A rule on payment timeouts catches payment timeouts.
- **Causes fire when nothing is wrong.** CPU at 90% with normal latency is a server earning its keep. Retries going up while every checkout succeeds is the retry policy doing its job.
- **Symptoms tell you how bad it is.** "7% of checkouts are failing" tells you how many customers are affected. "Payment timeouts: 41" tells you the number 41.

The causes don't go away. They go on the dashboard you open _after_ the page, where they help explain the symptom. The checkout from Part 3 returned `201`, so a rule watching only for HTTP errors would have missed it entirely. The customer still waited 4.2 seconds. Count that as a bad checkout, and keep the retry count for working out why.

One person's symptom is another person's cause, though. Slow database reads are a symptom for the team running the database and a possible cause for the checkout team. Page each team on the thing it owns and can fix. Prometheus puts it as: ["Only page on latency at one point in a stack."](https://prometheus.io/docs/practices/alerting/#online-serving-systems)

### One alert per metric

Most cause alerts don't come from a decision. They come from a habit. A new service ships with a set of metrics, and somebody writes one alert for each: CPU, memory, pod restarts, connection pool, payment timeouts, queue depth, 5xx count, p99. Every metric gets a threshold, whether or not anyone knows what the threshold means.

I saw this recently on a new microservice that launched with a handful of alerts (somewhere between five and ten, depending on who was counting), nearly all of them causes. When we sorted them by what a customer would actually notice, two were left. None of the metrics went away. They just stopped being able to wake anyone up.

![On the left, eight alerts, one per metric: 5xx count, p99 latency, payment timeouts, database pool usage, CPU, queue depth, worker pod restarts, and memory. An arrow labelled "Ask of each one: what would a customer notice?" points to the right, where only two pages remain: checkouts are slow or failing, and order confirmations are late, measured from order placed to email sent. A third box says all eight metrics stay on the dashboard, to open after the page.](../../assets/images/CausesToSymptoms.png)

So for each alert, ask what a customer would notice if it went wrong. When several alerts give the same answer, they're one symptom alert and a few dashboard panels. When an alert has no answer at all, it's a dashboard panel, or it's one of the exceptions below.

If this feels familiar, it's the brittle test problem. [Google's testing guidance](https://abseil.io/resources/swe-book/html/ch12.html#preventing_brittle_tests) calls a test brittle when it breaks after a harmless change, and the fix it recommends is to [test through the public API](https://abseil.io/resources/swe-book/html/ch12.html#test_via_public_apis) instead of the implementation. Cause alerts test the implementation. Resize the connection pool, add a cache, or switch payment providers, and half of them need rewriting, while customers noticed nothing. A symptom alert tests behaviour. You can swap payment providers without touching the checkout alert.

### When a cause deserves a page

Google makes one exception: [very definite, very imminent causes](https://sre.google/sre-book/monitoring-distributed-systems/#tying-these-principles-together-nqsJfw). These are problems customers can't see _yet_ but will soon, unless somebody acts.

- **Capacity with a deadline.** The database disk will be full in four hours. That's the [SRE book's own example](https://sre.google/sre-book/monitoring-distributed-systems/#saturation), and [Prometheus agrees](https://prometheus.io/docs/practices/alerting/#capacity) that being close to capacity often needs a human to avoid an outage.
- **No spare capacity left.** Two of three replicas are down. Everything still works, with nothing in reserve. The SRE book [counts this as imminent](https://sre.google/sre-book/monitoring-distributed-systems/#id-0vYuEFpSjSMtLfG).
- **Damage customers won't report.** Some failures aren't user-visible but still need a human. Prometheus's example is ["you are losing a lot of money"](https://prometheus.io/docs/practices/alerting/#online-serving-systems).
- **Work that has quietly stopped.** A batch job that hasn't succeeded for [at least two full runs](https://prometheus.io/docs/practices/alerting/#batch-jobs), or a dead-letter queue filling with orders that have to ship today.

For capacity, alert on the deadline, not the percentage:

```txt file="PromQL"
predict_linear(node_filesystem_avail_bytes{job="node",mountpoint="/var/lib/postgresql"}[6h], 4 * 3600) < 0
```

That fires when the last six hours of trend say free space runs out within the next four. "Disk at 81%" tells you nothing about when. If nobody can do anything before the deadline, or the deadline is next month, it's a ticket.

The same goes for the dead-letter queue from Part 2, which I said should always have an alert. It should. The question is which kind. A report that can be replayed tomorrow is a ticket. An order that has to ship in twenty minutes is a page.

## Start from the SLO you already have

Part 2 ended with an [SLO for order creation](/blog/posts/observability-02-metrics#slis-and-slos-metrics-that-mean-something-to-the-business). That SLO is the best source of pages you have, because it already says what customers expect and how much failure you've agreed to live with. It needs one fix first.

Quick refresher. The **SLI** (service level indicator) is what you measure: here, the share of checkouts that worked and were fast. The **SLO** (objective) is the target for it over a period. Ours: **over a rolling 30 days, 99.5% of eligible `POST /api/orders` attempts should create an order in under 300 ms.** Part 2's SLI said "successful requests," but failed attempts belong in the total too. Otherwise the fastest way to improve your latency number is to start failing quickly.

The **error budget** is the 0.5% left over, and it's a count, not money: out of 10,000 checkouts in a month, 50 can be slow or fail and you've still kept the promise. Slow and failed attempts spend it the same way. The alert's job is to tell you when you're spending it too fast.

Same lesson as Part 1's [optimistic log line](/blog/posts/observability-01-logs): **count each checkout once, after you know how it ended.** Not inside the retry loop, and not before the database commits.

The [ASP.NET Core request histogram](https://learn.microsoft.com/en-us/aspnet/core/metrics/http?view=aspnetcore-10.0#metric-httpserverrequestduration) already records duration, route, and status code. If those are enough to tell a good request from a bad one, use it, and add a histogram bucket boundary at your latency threshold. Here, "good" depends on the business result, so we add one [.NET counter](https://learn.microsoft.com/en-us/dotnet/core/diagnostics/metrics-instrumentation#get-a-meter-via-dependency-injection) with an `outcome` of either `good` or `bad`:

```cs file="Diagnostics/CheckoutMetrics.cs"
using System.Diagnostics.Metrics;

public enum CheckoutOutcome { Created, Rejected, Failed }

public sealed class CheckoutMetrics
{
    public const string MeterName = "MyCompany.OrderService.Checkout";

    private static readonly KeyValuePair<string, object?> Good = new("outcome", "good");
    private static readonly KeyValuePair<string, object?> Bad = new("outcome", "bad");
    private readonly Counter<long> _completed;

    public CheckoutMetrics(IMeterFactory meterFactory)
    {
        _completed = meterFactory.Create(MeterName)
            .CreateCounter<long>("orders.checkout.completed");

        _completed.Add(0, Good);
        _completed.Add(0, Bad);
    }

    public void Record(CheckoutOutcome outcome, TimeSpan elapsed)
    {
        if (outcome == CheckoutOutcome.Rejected)
            return;

        _completed.Add(1, outcome == CheckoutOutcome.Created
            && elapsed < TimeSpan.FromMilliseconds(300) ? Good : Bad);
    }
}
```

Record it in the endpoint, once the final result is known:

```cs file="Endpoints/Checkout.cs"
var started = Stopwatch.GetTimestamp();
var outcome = CheckoutOutcome.Failed;

try
{
    var result = await orders.TryCreateAsync(request, cancellationToken);
    outcome = result.Outcome;
    return result;
}
finally
{
    if (!isSyntheticCheckout)
        checkoutMetrics.Record(outcome, Stopwatch.GetElapsedTime(started));
}
```

Then register it alongside the OpenTelemetry setup from Part 2, and resolve it once at startup:

```cs file="Program.cs"
using OpenTelemetry.Metrics;

builder.Services.AddSingleton<CheckoutMetrics>();

builder.Services.AddOpenTelemetry()
    .WithMetrics(metrics => metrics
        .AddAspNetCoreInstrumentation()
        .AddMeter(CheckoutMetrics.MeterName)
        .AddPrometheusExporter());

var app = builder.Build();

app.MapPrometheusScrapingEndpoint();
app.Lifetime.ApplicationStarted.Register(() =>
    _ = app.Services.GetRequiredService<CheckoutMetrics>());
```

You need the startup line and both `Add(0, ...)` calls. Prometheus works out a rate from the change between samples. If the `bad` series first appears with a value of `1`, there's no earlier sample to compare it with, and that first failure never shows up as an increase. Creating both series at zero when the app starts gives Prometheus a chance to scrape the zero before anything goes wrong. It's not a guarantee: a failure in the first few seconds, before the first scrape, still slips through.

:::info[What counts as a bad checkout]
The rules for this example:

- **Bad:** payment provider timeouts, unknown payment errors, unhandled exceptions, cancellations after the handler starts, and orders that succeed but take 300 ms or more. A slow failure still counts once.
- **Not counted:** validation errors and genuine card declines. The service did its job; the customer's card didn't. `TryCreateAsync` returns `Rejected` only for those known business outcomes. An unknown error from the payment provider is not a decline.
- **Not counted either:** checkouts from your own test probe. `isSyntheticCheckout` comes from a test identity the server recognises, not a request header anybody can set.

Check that the target is reachable before you alert on it. If a healthy checkout spends 150 ms on order work and 80 ms on payment, 300 ms is a fair target. If payment alone takes 400 ms, pick a different number. You don't need a pager to tell you 400 is bigger than 300.
:::

:::warning[The handler doesn't see every customer]
This timer starts and stops inside the handler. It misses failures at the gateway, requests that never reach the handler, and a process that crashes before it records anything. If your promise is about the whole checkout, measure at the edge or in the client as well. Either way, keep an outside-in check. A green `/health` tells you that `/health` works.
:::

## When should the phone ring?

You now have a ratio of bad checkouts. The obvious rule is "page when it goes above 0.5%." That's where most teams start, and where the trouble starts too.

First, the three settings every alerting tool has, whatever it calls them:

- **Lookback window:** how much recent data each check looks at. At 02:13, a one-hour lookback asks about 01:13 to 02:13.
- **Evaluation frequency:** how often it checks. Every minute, the window slides forward a minute and the question is asked again.
- **Pending period:** how long the answer has to stay "yes" before the alert fires. Prometheus calls it `for:`, [Grafana calls it the pending period](https://grafana.com/docs/grafana/latest/alerting/fundamentals/alert-rule-evaluation/). `for: 1h` is not a one-hour lookback. It's sixty one-minute checks in a row all saying yes.

[Azure Monitor](https://learn.microsoft.com/en-us/azure/azure-monitor/alerts/tutorial-metric-alert) calls the first two "Lookback period" and "Check every." Mixing them up is the most common way to build an alert that's slow and noisy at the same time.

Google's SRE Workbook [judges an alerting rule on four things](https://sre.google/workbook/alerting-on-slos/#alerting-considerations):

| Property           | The question it answers                                  |
| ------------------ | -------------------------------------------------------- |
| **Precision**      | When it fires, is something actually wrong?              |
| **Recall**         | When something is actually wrong, does it fire?          |
| **Detection time** | How long after the problem starts does it fire?          |
| **Reset time**     | How long does it keep firing after the problem is fixed? |

Every simple rule trades one of these away for another. The Workbook walks through the usual attempts for a 99.9% SLO:

- **A short window, alerting above the target.** Detection is fast and precision is terrible. With a ten-minute window you [could get up to 144 alerts a day](https://sre.google/workbook/alerting-on-slos/#1-target-error-rate-slo-threshold), act on none of them, and still meet the SLO. At that point it's a hobby.
- **A long window.** Precision improves, but with a 36-hour window the alert [can keep firing for up to 36 hours](https://sre.google/workbook/alerting-on-slos/#2-increased-alert-window) after a complete outage ends.
- **A short window plus `for: 1h`.** It feels clever. A complete outage now takes an hour to page, by which point it has [used 140% of the month's budget](https://sre.google/workbook/alerting-on-slos/#3-incrementing-alert-duration), and a problem that keeps dipping back under the threshold may never page at all.

### Burn rate

A better question than "are we over the target right now?" is "how fast are we spending the budget?" That speed is the **burn rate**: the bad ratio divided by the budget. 1% bad against a 0.5% budget is a burn rate of 2. With steady traffic:

| Bad checkouts      | Burn rate | Whole 30-day budget gone in |
| ------------------ | --------- | --------------------------- |
| 0.5%               | 1x        | 30 days                     |
| 1%                 | 2x        | 15 days                     |
| 3%                 | 6x        | 5 days                      |
| 7.2%               | 14.4x     | about 2 days                |
| 100% (full outage) | 200x      | 3.6 hours                   |

A burn rate of 1x means you'll land exactly on the target at the end of the month. Nobody needs to wake up for that. At 200x, the month's budget is gone before breakfast.

The Workbook recommends paging when you've spent [2% of the budget in one hour, or 5% in six hours](https://sre.google/workbook/alerting-on-slos/#5-multiple-burn-rate-alerts), and opening a ticket at 10% in three days. Each long window also gets a [short window, about one twelfth as long](https://sre.google/workbook/alerting-on-slos/#6-multiwindow-multi-burn-rate-alerts), that has to agree. The long window says enough damage has happened to matter. The short window says it's still happening. Without it, you're back to an alert that keeps firing for hours after the fix.

Worked out for our 99.5% target:

| Send   | Long window | Short window | Burn rate | Bad checkouts in **both** windows | Budget spent (steady traffic) |
| ------ | ----------- | ------------ | --------- | --------------------------------- | ----------------------------- |
| Page   | 1 hour      | 5 minutes    | 14.4x     | More than 7.2%                    | 2%                            |
| Page   | 6 hours     | 30 minutes   | 6x        | More than 3%                      | 5%                            |
| Ticket | 3 days      | 6 hours      | 1x        | More than 0.5%                    | 10%                           |

Where does 14.4 come from? One hour is 1/720 of 30 days. Spending 2% of the budget in that hour means burning at 0.02 × 720 = 14.4 times the steady rate. The other rows work the same way. The "budget spent" column assumes every hour gets about the same traffic. If your overnight traffic is a tenth of your daytime traffic, the same ratio at night spends much less of the month's budget. Change the numbers if they don't fit your traffic.

The rules below check each region against the target separately. That's stricter than one global number, and it means a small region can't hide behind a big one. If your SLO is global, think of the regional pages as an early warning for it.

Written as a [Prometheus alerting rule](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/), the fast pair looks like this:

```yaml file="checkout.rules.yml"
groups:
  - name: checkout
    rules:
      - alert: CheckoutBudgetBurn
        expr: |
          (
            sum by (region) (rate(orders_checkout_completed_total{job="order-api",outcome="bad"}[1h]))
            /
            sum by (region) (rate(orders_checkout_completed_total{job="order-api"}[1h]))
          ) > 0.072
          and
          (
            sum by (region) (rate(orders_checkout_completed_total{job="order-api",outcome="bad"}[5m]))
            /
            sum by (region) (rate(orders_checkout_completed_total{job="order-api"}[5m]))
          ) > 0.072
        labels:
          severity: page
          service: checkout
          environment: production
        annotations:
          summary: "Checkouts are slow or failing in {{ $labels.region }}"
          runbook_url: "https://runbooks.example/checkout/budget-burn"
          dashboard_url: "https://dashboards.example/checkout?var-region={{ $labels.region }}"
```

Three things in that rule that are easy to get wrong:

- **`rate()` goes inside `sum()`.** [`rate()` handles counter resets](https://prometheus.io/docs/prometheus/latest/querying/functions/#rate) for each instance, which only works before you add them up. Summing the bad and total counts across instances and then dividing also means a replica serving 20 orders doesn't get the same vote as one serving 20,000.
- **`and` matches on `region`.** A bad hour in Europe doesn't combine with a bad five minutes in Asia.
- **There's no `for:`.** The hour is a lookback, not a waiting period. A full outage pushes both windows over the line within minutes.

The rule assumes the Prometheus exporter from Part 2, a scrape job called `order-api`, and a `region` label set on each scrape target. That's the region you deploy to, not where the customer lives. It also assumes this Prometheus only sees production. If staging reports to the same one, filter on environment before you sum, or a staging load test can page you. If you push metrics over OTLP instead, check [how the names and labels get translated](https://prometheus.io/docs/guides/opentelemetry/) before copying the query.

:::info[Not using Prometheus?]
The same alert in any tool is two queries and one condition:

- **Signal:** bad checkouts ÷ all eligible checkouts, per region.
- **Query A:** that ratio over the last 1 hour. **Query B:** the same ratio over the last 5 minutes.
- **Condition:** A > 7.2% **and** B > 7.2%, for the same region, on the same check.
- **Check every:** 1 minute. **Pending period:** none.

Don't put the hour in the pending period. That's the `for: 1h` mistake from above, with a nicer UI. If your tool has SLOs built in, look for burn-rate alerts before building this by hand. [Datadog's](https://docs.datadoghq.com/service_level_objectives/burn_rate/), for example, asks for exactly these numbers: a burn rate of 14.4, a 1-hour long window and a 5-minute short one.
:::

### How long until it fires?

You can work this out on paper before anything goes live. Assume traffic stays steady, the windows start clean, and the same share of checkouts keeps failing. Then the bad ratio over the long window climbs in a straight line, because every minute of bad traffic replaces a minute of good traffic, and the rule fires at roughly:

$$
\text{time to fire} \approx \text{long window} \times \frac{\text{threshold}}{\text{bad ratio}}
$$

That only applies when the bad ratio is above the threshold. Below it, the rule never fires, however long you wait. For our three rules, that works out to:

| Bad checkouts      | Fast page (1h, over 7.2%) | Slow page (6h, over 3%) | Ticket (3d, over 0.5%) |
| ------------------ | ------------------------- | ----------------------- | ---------------------- |
| 100% (full outage) | about 4 minutes           | about 11 minutes        | about 22 minutes       |
| 15%                | about 29 minutes          | 72 minutes              | about 2½ hours         |
| 4%                 | never                     | 4½ hours                | 9 hours                |
| 1%                 | never                     | never                   | 1½ days                |
| 0.5% or less       | never                     | never                   | never                  |

Read the table left to right: the first column that isn't _never_ is the first rule to fire. A full outage pages in minutes. A steady 4% pages before the end of the working day. A steady 1% opens a ticket and nobody loses sleep, which is right, because at that rate the budget lasts two weeks. Higher rates trip the ticket as well, but [Alertmanager](#send-it-to-someone-who-can-fix-it) holds it back while the page is firing for the same region. It arrives once the page clears.

The short window decides how quickly the page clears. With steady traffic, once the problem stops, the short window drops back under the threshold after about short window × (1 − threshold ÷ bad ratio). For the 15% case, that's under three minutes. Without the short window, the page would stay open until the bad minutes slid out of the long window.

Drawn out, the 15% case looks like this:

![A chart of the bad checkout ratio over 70 minutes. The actual ratio jumps to 15% at minute 0 and drops back at minute 30. The 5-minute window crosses the 7.2% threshold after about 2.4 minutes, which is 5 times 7.2 divided by 15. The 1-hour window climbs slowly and crosses it at about minute 29, which is 60 times 7.2 divided by 15, when about 2% of the budget is gone. The page clears at about minute 32.6, when the 5-minute window drops back under 7.2%, while the 1-hour window stays above it until about minute 61.](../../assets/images/BurnRateWindows.png)

These are estimates for when the _rule_ fires, with steady traffic. Real traffic is lumpier, and getting from the rule to a person adds a scrape, an evaluation and a short wait in Alertmanager (more on those [below](#choosing-windows-and-how-often-to-check)). I ran the same scenarios through Prometheus's rule-testing tool, and the rule fired and cleared within a minute or so of these numbers.

### Choosing windows and how often to check

Most bad windows were picked by feel, usually someone else's, three years ago. You can do better with two formulas and a calculator.

**1. Decide how fast you need to know, and pick the budget share from that.** Put the threshold into the time-to-fire formula and the window cancels out:

$$
\text{time to fire} \approx \frac{\text{budget share} \times \text{SLO period} \times \text{error budget}}{\text{bad ratio}}
$$

For a 30-day SLO with a 0.5% budget, a 2% budget share fires after about 4.3 minutes ÷ the bad ratio. That's about 4 minutes for a full outage and about 43 minutes when 10% of checkouts are bad. If your requirement is "10% bad checkouts should reach someone within half an hour," 2% is too slow and you need about 1.4%. A smaller share fires sooner, but it also lowers the threshold, so it fires for smaller problems too.

**2. Pick the long window from the smallest problem worth a page.** The threshold is:

$$
\text{threshold} = \text{budget share} \times \frac{\text{SLO period}}{\text{long window}} \times \text{error budget}
$$

For the fast page, that's 2% × 720 × 0.5% = 7.2%. Stretch the window to two hours with the same 2% and it pages for anything over 3.6%, eventually. Longer windows see smaller problems, and they also page for problems that could have waited until morning. Google's answer is two pairs: a fast one for big problems, a slower one with a bigger budget share for smaller ones, and a ticket for the rest.

**3. Make the short window about a twelfth of the long one.** It barely changes when the alert fires. It changes how quickly the alert stops once the problem does.

**4. Check your quietest hour.** One failed checkout crosses the threshold unless the long window holds at least 1 ÷ threshold checkouts, rounded up. For the fast page that's 14 an hour. For the slow page it's 34 in six hours. Check the quietest real hour in each region, not the daily average. If two unlucky failures at 4 AM would still page you, you have a low-traffic service, and the [next section](#quiet-is-not-the-same-as-healthy) is for you.

**5. Make every `rate()` range at least four times the scrape interval.** [Brian Brazil's rule of thumb](https://www.robustperception.io/what-range-should-i-use-with-rate/) leaves room for a slow or failed scrape. With a one-minute scrape, a 5-minute range is fine and a 2-minute one is too short.

**6. Evaluate rules about as often as you scrape.** Prometheus [defaults both to one minute](https://prometheus.io/docs/prometheus/latest/configuration/configuration/), though plenty of setups, including the example config Prometheus ships with, use 15 or 30 seconds. Checking more often than new samples arrive doesn't make anything faster. Checking much less often adds the gap straight onto your detection time. With one-minute defaults, waiting for the next scrape, the next evaluation, and Alertmanager's 30-second [`group_wait`](https://prometheus.io/docs/alerting/latest/configuration/#route) can add up to about two and a half minutes before the first alert in a new group reaches anyone. An alert that joins a group that's already been sent can wait up to a `group_interval` instead (five minutes in the config below). An alert that clears before `group_wait` is up is never sent at all, which for a blip is usually what you want.

**7. Leave `for:` off burn-rate alerts.** The Workbook [recommends against it](https://sre.google/workbook/alerting-on-slos/#3-incrementing-alert-duration) for SLO alerts, because the long window already does the waiting, and a `for:` only makes a full outage wait as long as a mild one. `for:` is for signals where one bad reading is normal and a run of them isn't.

:::success[The two numbers that matter]

- **The budget share decides how fast it fires.** At 2% of a 30-day budget, a full outage fires in about 4 minutes, whatever the window.
- **The long window decides how small a problem it can see.** A shorter window only pages for bigger problems.

Everything else (the short window, the scrape, the evaluation) is about clearing quickly and not adding delay.

:::

Not every alert is a burn rate, but the same idea carries over: the window has to be long enough to hold several of whatever you're counting.

| Alert                     | Look back over                        | Check every    | Fire when                                                                                   |
| ------------------------- | ------------------------------------- | -------------- | ------------------------------------------------------------------------------------------- |
| Burn rate, page           | 1h and 5m, or 6h and 30m              | 1 minute       | Both windows are over the threshold. No `for:`                                              |
| Burn rate, ticket         | 3 days and 6h                         | 1 to 5 minutes | Both windows are over the threshold. No `for:`                                              |
| Outside-in checkout probe | The last few attempts (one a minute)  | Every attempt  | It has kept failing for 3 minutes (`for: 3m`)                                               |
| Disk or quota running out | A trend over hours (`predict_linear`) | 1 to 5 minutes | The predicted deadline is closer than your response time                                    |
| Batch job                 | Time since the last success           | A few minutes  | [Two full runs](https://prometheus.io/docs/practices/alerting/#batch-jobs) have been missed |
| Metrics stopped arriving  | 10 minutes (`absent_over_time`)       | 1 minute       | Nothing arrived in the whole window. A ticket, not a page                                   |

A steady 4% is a good test of all this. The fast pair never sees it. The slow pair catches it after about four and a half hours, with 5% of the budget gone. In the [starter set](#a-starter-alert-set-for-a-new-service) at the end of this post, both pairs share one alert name, so a fast burn that slows down stays one alert as long as one of the pairs is still over its line. The cost: after a full outage, the page can stay open for up to half an hour after recovery while the 30-minute window catches up.

### Quiet is not the same as healthy

Ratios have two blind spots.

**Low traffic.** With one checkout at 3 AM, one failure is 100%. With none, there's no ratio at all. For a [low-traffic service](https://sre.google/workbook/alerting-on-slos/#low-traffic-services-and-error-budget-alerting), decide what a single failed order is worth before you add a minimum-traffic condition, because that condition can also hide a complete outage at low volume. A better fix is an outside-in probe: a check that places a test order every minute using a test account, with no real charge or shipment. Keep its results out of the customer ratio. Fifty successful test orders don't make the one real failure any better.

**No data.** If the service stops reporting metrics, there's no ratio, so the rule goes quiet right when you need it. For a region that should always report, alert when the samples stop:

```txt file="PromQL"
absent_over_time(orders_checkout_completed_total{job="order-api",region="eu-west"}[10m])
```

Run that through the page test, though. Missing metrics mean you can't see; they don't mean customers are hurting. Make it a ticket, and let the outside-in probe be what pages when checkout is actually broken. The probe also catches what the metric can't: failures at the gateway, and a service that keeps reporting but gets no traffic. Have it page when it keeps failing for a few minutes, not on a single miss.

Finally, check that alerts can actually reach someone using [something outside your monitoring stack](https://prometheus.io/docs/practices/alerting/#metamonitoring). An alert about a broken monitoring system, sent by the broken monitoring system, is not much of a backup.

## What a good page says

The rule decides when the phone rings. The notification decides whether the person holding it can do anything useful in the next five minutes. Write it for someone who was asleep ninety seconds ago and has never seen this service. Possibly you.

A good page answers these without a single click:

1. **What is broken,** in customer terms. "Checkouts are slow or failing," not `CheckoutBudgetBurn`.
2. **Where.** Region, environment, service.
3. **How bad.** The current value and the target.
4. **Since when.** Most paging tools show when the alert started firing. Make sure yours does.
5. **What to do first.** A link to the runbook, and a link to a dashboard already filtered to the same region.

Compare what most pages look like:

```txt
[FIRING:1] CheckoutBudgetBurn
```

with what this one should look like, once your notification template puts the pieces together:

```txt
PAGE · checkout · production · eu-west · since 02:13 UTC
Checkouts are slow or failing in eu-west
7.6% bad over 1h, 1.3% over 6h. Target: under 0.5%.
First: confirm the impact on the dashboard, then check recent deploys.
Runbook:   https://runbooks.example/checkout/budget-burn
Dashboard: https://dashboards.example/checkout?var-region=eu-west
```

In Prometheus, **labels** identify and route an alert, and **annotations** describe it. Put `severity`, `service`, `environment`, and `region` in labels, because routing and grouping depend on them. Put the summary, current values, and links in annotations. Keep the current value out of labels. Prometheus treats a different set of labels as a different alert, so a label that changes with the value turns one alert into a new alert every time the number moves.

Use two severities: `page` and `ticket`. Every extra level is somewhere for alerts to go and not be read. `warning` is where alerts go to retire.

## Runbooks that aren't fiction

A page tells someone that something is wrong. A runbook tells them what to do about it.

Google calls them playbooks. Microsoft teams usually say TSG, short for troubleshooting guide. Most tools say runbook, as in the `runbook_url` annotation on most published Prometheus rules, so that's what I'll use. They're the same document: how to check, how to stop the damage, and where to look next.

Whatever you call them, they work. Google's SRE book reports that writing down the response ahead of time gives [roughly a 3x improvement in time to recovery](https://sre.google/sre-book/introduction/#emergency-response-g0sKcpiL) compared with "winging it." The catch is that most runbooks are written once, in the calm week after an incident, by the one person who will never need them.

Hold every runbook to a few rules:

- **One runbook per page, linked from the page.** If someone has to search the wiki at 2 AM, the runbook doesn't exist.
- **Check the impact first.** The first step confirms what the page claims, so nobody spends an hour fixing a monitoring glitch.
- **Stop the damage, then find the cause.** Roll back first. The root cause will still be there in the morning.
- **Write for someone who wasn't in the meeting.** No "check the usual dashboard." Link it. If a step needs special access, say which, and how to get it.
- **Say when to escalate,** and to whom.
- **Have someone else try it.** [AWS's runbook guidance](https://docs.aws.amazon.com/wellarchitected/latest/operational-excellence-pillar/ops_ready_to_support_use_runbooks.html) recommends exactly that. Have them do it with the permissions they'll actually have on call. That's how you find out the rollback button is only visible to the person on holiday.

Every runbook can follow the same shape. The person reading it is tired, so they shouldn't have to learn a new layout each time:

```md file="runbooks/_template.md"
# <Alert name>: <what customers notice, in one line>

Owner: <team> · Escalate to: <team or person> · Last tried: <date, by whom>

What this means: <the condition in plain words, and why it's worth waking up for>

## 1. Confirm the impact

<Links that show whether the page is real, and what normal looks like.>

## 2. Stop the damage

<Safe actions, most likely first: roll back, fail over, turn off a feature.
When each one applies, and how to undo it.>

## 3. Find the cause

<Where to look, in order. Dashboards, traces, logs, dependencies.>

## 4. Confirm it's over

<What "recovered" looks like, and what to write down.>

## Escalate when

<A time limit, a blast radius, or anything you're not allowed to touch.>
```

And here it is filled in for the checkout page:

```md file="runbooks/checkout-budget-burn.md"
# CheckoutBudgetBurn: checkouts are slow or failing

Owner: checkout team · Escalate to: payments on-call · Last tried: <date, by whom>

What this means: checkouts in one region are slow (300 ms or more) or failing
fast enough to use 2% of the 30-day error budget in an hour, or 5% in six
hours. In both cases the matching short window (5 or 30 minutes) agrees, so
it's still happening.

## 1. Confirm the impact (5 minutes)

- Open the checkout dashboard for the region in the page. The page shows the
  1-hour and 6-hour ratios. Check which one is over its line, then read the
  matching short-window ratio and the request volume together.
- Compare with the other regions and with the outside-in checkout probe.

## 2. Stop the damage

- Check the deploy timeline for order-api and payment-service in this region.
- Bad ratio jumped with a new version: pause the rollout. Roll back if the
  release notes say the previous version works with the current database
  schema. If they don't say, escalate rather than guess.
  (Link the rollback procedure here.)
- Payment provider timing out across all versions: page payments on-call.
  Do not replay real charges to test it.

## 3. Find the cause

- Open a slow or failed POST /api/orders trace from that region and time. If
  payment is the long span, read its retry events and the logs with the same
  trace ID.
- Traces are kept for errors, for requests over 2 s, and for a 5% sample of
  the rest. Most checkouts between 300 ms and 2 s have logs but no trace.

## 4. Confirm it's over

- Checkout is healthy again when the 5-minute bad ratio is back to normal,
  traffic is normal, and the probe passes.
- The page may stay open for up to 30 minutes after that, while the short
  window catches up. Don't treat that as a sign the fix failed.
- Write down what you changed and when.

## Escalate when

- You can't stop it within 30 minutes, or other regions are affected: open an
  incident and call the escalation contact.
- The fix needs a database change or a payment provider setting. Those need
  their owners.
```

Keep runbooks in the same repository as the alert rules, so a change to the rule and a change to the runbook land in the same pull request. A runbook that describes last year's architecture is fiction with numbered steps.

## Send it to someone who can fix it

The rule decides _whether_ to notify. [Alertmanager](https://prometheus.io/docs/alerting/latest/alertmanager/) decides who gets told, how many notifications that turns into, and what stays quiet. A lot of the noise people blame on their alert rules is really a routing problem.

```yaml file="alertmanager.yml"
route:
  receiver: platform-tickets
  group_by: [alertname, service, environment, region]
  group_wait: 30s
  group_interval: 5m
  repeat_interval: 12h
  routes:
    - matchers: [service="checkout"]
      receiver: checkout-tickets
      routes:
        - matchers: [severity="page"]
          receiver: checkout-pager
          repeat_interval: 1h

receivers:
  - name: checkout-pager
    pagerduty_configs:
      - routing_key_file: /etc/alertmanager/secrets/checkout-pagerduty-key
  - name: checkout-tickets
    webhook_configs:
      - url: https://tickets.example/hooks/checkout
  - name: platform-tickets
    webhook_configs:
      - url: https://tickets.example/hooks/platform

inhibit_rules:
  - source_matchers: [alertname="CheckoutBudgetBurn"]
    target_matchers: [alertname="CheckoutBudgetBurnSlow"]
    equal: [environment, region]
```

What each part is for:

- **Route by owner.** Checkout alerts go to the checkout team: pages to its pager, everything else to its ticket queue. Anything no route matches lands in a platform ticket queue instead of waking a stranger. Then fix the route.
- **[Group](https://prometheus.io/docs/alerting/latest/alertmanager/#grouping) what belongs together.** Within a route, alerts with the same name, service, environment, and region become one notification. `group_wait` holds the first notification for 30 seconds so related alerts can arrive together. That's how forty pod alerts become one message listing forty pods.
- **[Inhibit](https://prometheus.io/docs/alerting/latest/alertmanager/#inhibition) the duplicate.** While the budget-burn page is firing for a region, the slow-burn ticket for that same region stays quiet. The person on call already knows. Keep inhibition rules this specific. A rule that lets any page hide any ticket will eventually hide one you needed.
- **Keep silences narrow.** For planned maintenance, silence the specific alerts affected and set an end time. "Silence everything for checkout during the deploy" is how a bad deploy goes unnoticed.

LinkedIn learned the value of grouping the hard way. When they automated escalation with [Iris and Oncall](https://www.linkedin.com/blog/engineering/open-source/open-sourcing-iris-and-oncall), they found their operations centre had been quietly making one call for a whole batch of related alerts. Automate the calls, and all that noise reached engineers directly. Making the calls faster only delivered the noise sooner.

## On-call that doesn't ruin weekends

Good alerts make on-call bearable. Fairness is a team problem:

- **Name a primary and a backup.** Agree how quickly a page must be acknowledged, and practise what happens when the primary doesn't answer. Finding out during a real incident is too late.
- **Hand over properly.** At the Friday handover, the incoming person should know about open incidents, risky changes going out, and anything currently silenced.
- **Budget the interruptions.** Google aims for [no more than two events per 8–12 hour on-call shift](https://sre.google/sre-book/introduction/#ensuring-a-durable-focus-on-engineering-2ksLtair), so each one gets handled properly and followed up. Fewer than one per shift, they add, wastes the on-call engineer's time. Pick your own number, but pick one. If the rotation keeps going over it, fix the alerts, not the person on call.
- **Give time back.** After a rough night, the backup covers the morning. You don't need to be Google to stop scheduling the person who was up until four for the nine o'clock release.
- **Report pager load like you report latency.** Google reviews [page frequency in quarterly reports to management](https://sre.google/sre-book/monitoring-distributed-systems/#the-long-run-MQsWTMS7). If nobody outside the rotation sees the number, nobody outside the rotation will fund fixing it.

Then, every week, review the pages that actually went out:

- Which ones led someone to do something?
- Which were duplicates of another page?
- Which fired with nobody affected?
- **What did customers report that never paged?** The SRE book calls postmortems for incidents that didn't page ["even more valuable"](https://sre.google/sre-book/introduction/#ensuring-a-durable-focus-on-engineering-2ksLtair), because they point to gaps in your monitoring.

Do this at the handover: pick one rule to fix or delete, and give the owner time to do it.

## How to mess up alerts (a field guide)

Like the [metrics](/blog/posts/observability-02-metrics) and [tracing](/blog/posts/observability-03-traces) field guides, most of these are easier to recognise after they've cost you a weekend.

### The alert for every metric

The service has twelve metrics, so it has twelve alerts, each with a round-number threshold nobody has looked at since the day it was written. When the database slows down, five of them fire at once, and the first ten minutes of the incident go on working out that they're all the same problem.

**The fix:** the [sorting exercise from earlier](#one-alert-per-metric). One alert per symptom, and everything else on the dashboard. Twelve metrics is fine. Twelve ways to wake you up is a choice.

### The `for: 10m` bandage

A rule keeps flapping, so somebody adds `for: 10m`. It's the alerting version of turning up the radio so you can't hear the engine. Now it only fires if the condition holds at every evaluation for ten straight minutes. A service that fails for five minutes, recovers for five, and repeats keeps resetting the timer. The SRE Workbook has [this exact case](https://sre.google/workbook/alerting-on-slos/#3-incrementing-alert-duration): for a 99.9% SLO, three 100% error spikes ten minutes apart never trigger the alert and still use up 35% of the month's budget.

**The fix:** fix what the rule measures. Use a longer window, or a burn rate. If the real problem is an alert that resolves and fires again during the same incident, Prometheus has [`keep_firing_for`](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/#defining-alerting-rules). It keeps an alert firing after it has fired. It won't make a rule fire sooner.

### The percentile with nobody behind it

Part 3 began its investigation from "p99 latency for `POST /api/orders` exceeded 2s." That's a good question to ask before opening traces. It's a poor thing to page on. With twelve requests in five minutes at 3 AM, the slowest one or two decide the p99, and the number doesn't tell you how many customers waited. The p99 of twelve requests is mostly an opinion.

**The fix:** page on the share of bad checkouts against the target, as above. Keep the percentile on the dashboard and use it to pick which traces to open. A ratio doesn't solve low traffic on its own, though. One bad checkout out of twelve is still 8.3%. Show the bad count and the total next to the ratio.

### The page everyone knows how to fix

The disk-cleanup page fires most Saturdays. Whoever is on call logs in, runs the same script, and goes back to sleep. Nobody has written it down because everybody knows. The SRE book calls [pages with rote, algorithmic responses a red flag](https://sre.google/sre-book/monitoring-distributed-systems/#gmail-predictable-scriptable-responses-from-humans-BVs1h4SD), and treats a team's unwillingness to automate them as a sign of a bigger problem.

**The fix:** automate the cleanup tonight, then find out what keeps filling the disk. The script lets everyone sleep. Only the second part means there's nothing left to clean up.

### The temporarily disabled rule

The rule was noisy during a migration, so somebody commented it out with `# TODO: re-enable after migration`. The migration finished in March. The comment is still there. Its author left in June.

**The fix:** don't disable rules in config. Use a silence with an end date, so it expires on its own. If the rule is wrong, fix it or delete it in a pull request where someone can disagree.

### The rule that can't fire

A later refactor renamed the metric. The rule now matches no data at all. A Prometheus rule with no results doesn't fire, so it looks exactly like a healthy service. It has a perfect record. It has never been wrong, because it has never been anything.

**The fix:** keep [`promtool` tests](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/) next to the rules and run them in CI, including at least one case where the alert should fire. After renaming a metric, check in production that the inputs still exist and that the ratio, without the threshold, returns data. A healthy rule with the threshold applied returns nothing, so that query alone tells you nothing.

## A starter alert set for a new service

For a new service, start with this:

- **One SLO for each user journey that matters,** with each attempt counted once as good or bad.
- **One burn-rate page** with a fast pair (1 hour) and a slow pair (6 hours), and **one burn-rate ticket** (3 days).
- **An outside-in probe** that pages when it keeps failing, and a ticket when metrics go missing.
- **Cause-based pages only when they pass the page test:** definite, imminent, and someone can act in time.
- **A runbook for every page,** linked from the alert.
- **Routing by owner,** with grouping and inhibition, as above.
- **Tests for every rule,** run in CI.

The full rule file, which replaces the shorter one from earlier. [Recording rules](https://prometheus.io/docs/prometheus/latest/configuration/recording_rules/) calculate each window's ratio once, so the alerts and your dashboards read the same numbers. The names loosely follow the `level:metric:operations` convention from the [Prometheus recording rule guidance](https://prometheus.io/docs/practices/rules/).

```yaml file="checkout.rules.yml"
groups:
  - name: checkout
    rules:
      - record: region:orders_checkout_bad:ratio_rate5m
        expr: |
          sum by (region) (rate(orders_checkout_completed_total{job="order-api",outcome="bad"}[5m]))
          /
          sum by (region) (rate(orders_checkout_completed_total{job="order-api"}[5m]))
      - record: region:orders_checkout_bad:ratio_rate30m
        expr: |
          sum by (region) (rate(orders_checkout_completed_total{job="order-api",outcome="bad"}[30m]))
          /
          sum by (region) (rate(orders_checkout_completed_total{job="order-api"}[30m]))
      - record: region:orders_checkout_bad:ratio_rate1h
        expr: |
          sum by (region) (rate(orders_checkout_completed_total{job="order-api",outcome="bad"}[1h]))
          /
          sum by (region) (rate(orders_checkout_completed_total{job="order-api"}[1h]))
      - record: region:orders_checkout_bad:ratio_rate6h
        expr: |
          sum by (region) (rate(orders_checkout_completed_total{job="order-api",outcome="bad"}[6h]))
          /
          sum by (region) (rate(orders_checkout_completed_total{job="order-api"}[6h]))
      - record: region:orders_checkout_bad:ratio_rate3d
        expr: |
          sum by (region) (rate(orders_checkout_completed_total{job="order-api",outcome="bad"}[3d]))
          /
          sum by (region) (rate(orders_checkout_completed_total{job="order-api"}[3d]))

      - alert: CheckoutBudgetBurn
        expr: |
          (
            region:orders_checkout_bad:ratio_rate1h > (14.4 * 0.005)
            and
            region:orders_checkout_bad:ratio_rate5m > (14.4 * 0.005)
          )
          or
          (
            region:orders_checkout_bad:ratio_rate6h > (6 * 0.005)
            and
            region:orders_checkout_bad:ratio_rate30m > (6 * 0.005)
          )
        labels:
          severity: page
          service: checkout
          environment: production
        annotations:
          summary: "Checkouts are slow or failing in {{ $labels.region }}"
          description: >-
            {{ with printf "region:orders_checkout_bad:ratio_rate1h{region='%s'}" $labels.region | query }}{{ . | first | value | humanizePercentage }}{{ end }}
            bad over 1h,
            {{ with printf "region:orders_checkout_bad:ratio_rate6h{region='%s'}" $labels.region | query }}{{ . | first | value | humanizePercentage }}{{ end }}
            over 6h. Target: under 0.5%.
          runbook_url: "https://runbooks.example/checkout/budget-burn"
          dashboard_url: "https://dashboards.example/checkout?var-region={{ $labels.region }}"

      - alert: CheckoutBudgetBurnSlow
        expr: |
          region:orders_checkout_bad:ratio_rate3d > 0.005
          and
          region:orders_checkout_bad:ratio_rate6h > 0.005
        labels:
          severity: ticket
          service: checkout
          environment: production
        annotations:
          summary: "Checkout in {{ $labels.region }} is over its error target in both the 3-day and 6-hour windows"
          runbook_url: "https://runbooks.example/checkout/budget-burn"

      - alert: CheckoutMetricsMissing
        expr: absent_over_time(orders_checkout_completed_total{job="order-api",region="eu-west"}[10m])
        labels:
          severity: ticket
          service: checkout
          environment: production
        annotations:
          summary: "No checkout metrics from eu-west for 10 minutes"
          runbook_url: "https://runbooks.example/checkout/metrics-missing"
```

The `description` uses the [`query` template function](https://prometheus.io/docs/prometheus/latest/configuration/template_reference/) to show both the 1-hour and 6-hour ratios, whichever pair fired. Add one `CheckoutMetricsMissing` rule for each region you expect to report. The probe's page depends on which probing tool you use, so it isn't shown here.

The 3-day window reads a lot of samples on every evaluation. If that gets expensive, evaluate that recording rule in its own group, less often, but no less often than every five minutes. Prometheus stops returning a recorded value it hasn't seen for five minutes, and the ticket would flicker on and off.

Then test the rules before they're allowed anywhere near a phone. This file checks that a full outage pages within about five minutes, with the text you expect, and that a three-minute spike pages nobody:

```yaml file="checkout.rules.test.yml"
rule_files:
  - checkout.rules.yml

evaluation_interval: 1m

tests:
  # 6h40m of clean traffic, then a complete outage.
  - interval: 1m
    input_series:
      - series: 'orders_checkout_completed_total{job="order-api",region="eu-west",outcome="good"}'
        values: "0+100x400 40000x30"
      - series: 'orders_checkout_completed_total{job="order-api",region="eu-west",outcome="bad"}'
        values: "0x400 100+100x30"
    alert_rule_test:
      - eval_time: 403m
        alertname: CheckoutBudgetBurn
        exp_alerts: []
      - eval_time: 406m
        alertname: CheckoutBudgetBurn
        exp_alerts:
          - exp_labels:
              severity: page
              service: checkout
              environment: production
              region: eu-west
            exp_annotations:
              summary: "Checkouts are slow or failing in eu-west"
              description: "10.02% bad over 1h, 1.667% over 6h. Target: under 0.5%."
              runbook_url: "https://runbooks.example/checkout/budget-burn"
              dashboard_url: "https://dashboards.example/checkout?var-region=eu-west"

  # A three-minute spike should not page anyone.
  - interval: 1m
    input_series:
      - series: 'orders_checkout_completed_total{job="order-api",region="eu-west",outcome="good"}'
        values: "0+100x400 40000x3 40100+100x30"
      - series: 'orders_checkout_completed_total{job="order-api",region="eu-west",outcome="bad"}'
        values: "0x400 100+100x2 300x30"
    alert_rule_test:
      - eval_time: 403m
        alertname: CheckoutBudgetBurn
        exp_alerts: []
      - eval_time: 420m
        alertname: CheckoutBudgetBurn
        exp_alerts: []
```

`0+100x400` means "start at 0 and add 100 every minute, 400 times." That's six hours and forty minutes of 100 checkouts a minute before anything goes wrong. You need all of it. On my first attempt I gave the test only an hour of it, and the three-minute spike paged. With one hour of data, the six-hour window is really a one-hour window, and three bad minutes look like a slow burn. A newly added region has the same problem in production. Turn its burn-rate rules on once it has six hours of data, and let the probe cover it until then. The 3-day ticket will be jumpy for its first few days too.

In CI, run:

```bash
promtool check rules checkout.rules.yml
promtool test rules checkout.rules.test.yml
amtool check-config alertmanager.yml
```

Passing those means the files are right. It doesn't mean anything is connected. Before you trust it in production:

- Open `/metrics` and check that both `outcome` series are there, with the `region` label you expect.
- Make one good and one bad test checkout, and watch the right counters move.
- Check that Prometheus has loaded the rules (its `/rules` page lists them).
- Send a test page and a test ticket through the real routing, to a real phone and a real queue.

That last one is a drill, and it's worth repeating. An alert rule can be perfectly correct and deliver its findings to a Slack channel nobody has opened since the reorg.

## Wrapping up

Everything else in this series waits for you to open it. Alerts come and find you. Most setups do that far too often, for things that don't need a human, until nobody believes the phone.

The short version:

- **Every alert pages someone, opens a ticket, or gets deleted.** Anything else belongs on a dashboard.
- **Page on symptoms.** What customers feel, not what you guess is causing it. One alert per metric is how you end up with ten alerts for two problems. Page on causes only when they're definite, imminent, and someone can act in time.
- **Alert on how fast you're spending the error budget.** Two windows per alert: the long one says it matters, the short one says it's still happening.
- **Pick windows with arithmetic, not by feel.** The budget share decides how fast it fires. The long window decides how small a problem it sees. Then check what one bad event does at your quietest hour.
- **Write the page for a half-asleep stranger.** What, where, how bad, and links to the runbook and a dashboard.
- **Ship a runbook with every page.** Confirm the impact, stop the damage, then find the cause.
- **Route by owner, group duplicates, and keep silences narrow.**
- **Review what actually paged, every week.** Fix or delete at least one rule each time.

Do all that, and the 2 AM page will at least be worth answering. You still won't enjoy it.

Next up: **dashboards**. The first panel should answer the question the page just asked. Whatever `node-exporter` felt like sharing can come later.

:::info[Observability series]
This post is part of **Observability for Backend Engineers Who Don't Want Dashboard Theater**, a series about production visibility that tries very hard not to become a collection of expensive screenshots.

| Part | Post                                                                                         |
| ---- | -------------------------------------------------------------------------------------------- |
| 1    | [Your Logs Are Lying to You](/blog/posts/observability-01-logs)                              |
| 2    | [Metrics: Because "It Feels Slow" Isn't an SLO](/blog/posts/observability-02-metrics)        |
| 3    | [Traces: Following a Request Through the Haunted House](/blog/posts/observability-03-traces) |
| 4    | **Alerts That Don't Make You Hate Your Phone** ← you are here                                |
| 5    | Dashboards: The One Good One vs The Fifty Nobody Opens _(coming next)_                       |

:::

---

_This is Part 4 of the [Observability for Backend Engineers](/blog/tags/observability-for-backend-engineers) series._
