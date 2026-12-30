---
title: "Traces: Following a Request Through the Haunted House: Distributed Tracing for Backend Engineers"
description: "Follow a slow order through .NET services with OpenTelemetry. Learn what to trace, how context crosses HTTP and queues, and how to read the waterfall."
pubDatetime: 2026-12-24T00:00:00Z
author: Mitesh Shah
featured: false
draft: false
tags:
  - observability
  - Observability for Backend Engineers
  - backend
  - C#
  - ASP.NET Core
  - tracing
---

This is Part 3 of **Observability for Backend Engineers Who Don't Want Dashboard Theater**. [Part 1 covered logs](/blog/posts/observability-01-logs). [Part 2 covered metrics](/blog/posts/observability-02-metrics). Between them, you can tell that orders are slow and find six services that would like you to know they're doing fine.

Now we need to follow one order through all six.

## Table of contents

## The problem traces solve

A request hits your API gateway and lands in the order service. Inventory misses the Redis cache and checks the database. The order service waits for the payment service, which calls a payment provider, hits a three-second timeout, and succeeds on retry. The order service publishes an event for a worker and replies to the customer. The worker's job isn't part of what the customer waited for.

The customer waited 4.2 seconds. The latency metric tells you how often that happens. The logs tell you what each service bothered to write down. Without a trace, it's your job to line up those timestamps and hope everyone remembered to carry the correlation ID.

A trace puts the recorded operations on one timeline. In this case, the two payment attempts and the wait between them account for 3.8 seconds. That is a much shorter meeting. A trace only shows the spans your instrumentation observed and your pipeline kept, though. Missing evidence is not evidence that the worker took the day off.

## What a trace actually is

- A **trace** is a collection of spans that share a single trace ID. It represents the recorded journey of an operation through your system.
- A **span** is a single unit of work within that trace. Handling an HTTP request, querying the database, and calling the payment API would each be a span.
- Spans have a **parent-child** relationship. The root span starts the trace: an incoming HTTP request, a scheduled job, or another entry point. A child represents work initiated by its parent; it can start after the parent ends, as with a queued message.

Every span carries:

| Field              | What it is                                                      |
| ------------------ | --------------------------------------------------------------- |
| **Trace ID**       | A globally unique identifier shared by all spans in the trace   |
| **Span ID**        | Identifies this span within its trace                           |
| **Parent Span ID** | The parent span's ID; absent for a root span                    |
| **Operation name** | What this span represents (`POST /api/orders`, `SELECT orders`) |
| **Start time**     | When the work began                                             |
| **Duration**       | How long it took                                                |
| **Status**         | Unset, Ok, or Error                                             |
| **Attributes**     | Key-value pairs of additional context                           |
| **Events**         | Timestamped annotations within the span                         |

A waterfall draws each span as a bar: its left edge is the start, its width is the duration, and indentation shows the parent-child relationship. Here's a simplified cross-service trace, measured from when the order service got the request. The snippets below focus on `CreateOrder`, payment, and the message handoff. Inventory and Redis are shown as they might appear if those services were instrumented too.

### The anatomy of a trace waterfall

![A trace waterfall for one 4.2-second order: POST /api/orders contains CreateOrder, whose validation, inventory, and database spans all finish within 150 ms. payment.charge then takes about 4 seconds. Inside the payment service, the first provider attempt times out after 3,000 ms, there is a 400 ms gap, and the second attempt succeeds in 400 ms. A short send orders.created span finishes the request.](../../assets/images/TraceWaterfall.png)

Read it top to bottom, then left to right. The usual suspects (validation, inventory, the database) are done by 150 ms. The first payment attempt took 3,000 ms and failed. Then nothing happened for 400 ms, and the retry succeeded. Check the payment service's retry logs or span events to see whether that gap was backoff. The client and server spans overlap because they describe the same call from two sides, so don't add their durations together.

## A log line vs a span (or: why correlation IDs aren't enough)

Part 1 put a correlation ID on every log line, so one query already pulls every line for a request across every service. If you're wondering why that isn't a trace, I wondered the same thing for longer than I'd like to admit.

The short version: a log line records a moment. A span records a stretch of time, and it knows which other span it happened inside. That sounds like a small difference. It turns out to be most of this post, so here's an example.

### The same request, twice

A customer opens their order summary. `order-api` asks three services for the customer, the prices, and a shipping quote, all at the same time, then builds the response. It took 2.3 seconds. Here are the logs, filtered by correlation ID:

```text
10:42:01.002  order-api     Request started GET /api/orders/{id}/summary  CorrelationId=abc-123
10:42:01.041  customer-svc  Customer loaded in 31 ms                      CorrelationId=abc-123
10:42:01.047  pricing-svc   Prices calculated in 38 ms                    CorrelationId=abc-123
10:42:03.268  shipping-svc  Quote calculated in 29 ms                     CorrelationId=abc-123
10:42:03.301  order-api     Request finished 200 in 2299 ms               CorrelationId=abc-123
```

Every line is true, and the correlation ID did its job: these are all the lines for this request. Add up the durations and you get 98 ms. The customer waited 2,299 ms. That leaves about two seconds nobody has claimed, and every team has a log line proving it wasn't them.

You can stare at the timestamps for a while. The shipping line arrives two seconds after the others. Maybe `order-api` called the services one at a time and something before shipping was slow. Maybe `shipping-svc` started late. Maybe an attempt went somewhere and never logged anything. The logs can't tell you which, because each line only describes the moment it was written. Nobody writes a log line that says "I am currently waiting."

Here's the same request as a trace:

```text
                                           Start    End (ms)
GET /api/orders/{id}/summary (server)         0    2299
  GET customer-svc (client)                   3      40
    GET /customers/{id} (server)              6      37
  GET pricing-svc (client)                    3      46
    GET /prices (server)                      5      43
  GET shipping-svc (client)                   3    2268
    GET /quotes (server)                   2237    2266
```

The three calls started together at 3 ms, so the response waited for the slowest one. Customer and pricing are off the hook.

The interesting part is shipping. Its client span (the call leaving `order-api`) starts at 3 ms. Its server span (the request arriving at `shipping-svc`) starts at 2,237 ms. For 2.2 seconds, the request had left one service and not yet reached the other.

That time went somewhere in between: waiting for a connection, DNS, TLS, a proxy, or an instance that wasn't answering. Neither service logged it because neither service's code was running. On .NET 9 and later you can turn on the [experimental connection spans](https://learn.microsoft.com/en-us/dotnet/fundamentals/networking/telemetry/tracing), and the next slow trace shows an `HTTP wait_for_connection` span of 2.2 seconds under the shipping call. In this story, someone had set `MaxConnectionsPerServer` to 10 for `shipping-svc`, and a nightly export job was holding all ten connections. The export job's logs said everything was fine. They were correct, about the export job.

One caveat: client and server spans come from different machines, so comparing their start times depends on the clocks agreeing. A few milliseconds of skew is normal. Two seconds is not skew.

### What a span has that a log line doesn't

|                               | Log line                                     | Span                                                                       |
| ----------------------------- | -------------------------------------------- | -------------------------------------------------------------------------- |
| **Shape**                     | A moment                                     | A start and an end                                                         |
| **Relationship**              | Shares an ID with other lines, if you add it | Points at its parent span; only the root span has none                     |
| **Who writes it**             | Whoever remembered to                        | Frameworks at every HTTP call, query, and message, plus you                |
| **Time between records**      | Unaccounted for                              | Covered by a span, or visibly a gap                                        |
| **A call that never arrived** | Silent                                       | A client span with no server span under it                                 |
| **Concurrency**               | Interleaved lines you untangle by hand       | Overlapping bars                                                           |
| **Keeping or dropping**       | Line by line                                 | The whole trace together (see [Sampling](#sampling-which-traces-you-keep)) |

Two of those rows are why tracing is worth the setup.

**Logs only answer questions someone thought to ask.** If someone had logged "waited 2.2 s for a connection," the logs would have found it. Nobody did, because nobody expected the connection pool to be the problem. Nobody ever does. Spans get recorded at every boundary whether or not anyone thought it was interesting.

**Spans can be added up.** Every span has the same fields: name, kind, duration, parent, status. So a tracing backend can answer questions across thousands of requests without parsing any text: which dependency is slowest for this route, which services call which, what share of slow orders were slow because of payment. With logs, each of those questions starts with a regex and ends with a spreadsheet.

The order summary shows two patterns: parallel calls where only the slowest one matters, and time lost between a client and its server. There are a few more in [reading the waterfall](#practical-debugging-with-traces-reading-the-waterfall) later on.

### "So a span is a log line with a start and an end?"

Structurally, pretty much. You could log a "started" and a "finished" line with an operation ID and the caller's operation ID. Then you'd also need to:

- generate those IDs the same way in every service
- pass the caller's ID across every HTTP call and every queue message
- pair each "started" with its "finished," including the "finished" that never got written because the process died
- get every library you depend on to do the same thing, with the same field names
- build a viewer that draws the result as a timeline

By the end of that list, you've built distributed tracing yourself, with fewer tools and more meetings.

Is a trace an event log, then? Not really. An event log is a list of things that happened, usually on one machine, in the order they happened. A trace is a tree of timed operations for one request across several machines. The closest thing a trace has to a log line is a span event, which is a timestamped note attached to a span. More on those below.

### Keep the correlation ID anyway

Traces don't replace logs. Logs hold the details a span shouldn't: which rule rejected the order, the validation error, the full exception. Put the trace ID on every log line ([covered later](#how-trace-ids-appear-in-logs)) and you can go from a span to its logs and back.

A business correlation ID is still useful for questions like "everything that happened to order 42 this week," which covers many requests and so many traces. And if you already pass a correlation ID header, you already know where headers get lost. `traceparent` will get lost in the same places.

## What it takes to trace a request

Every tracing setup, in any language and with any vendor, does four jobs:

1. **Record spans** around work worth timing.
2. **Propagate context** so the next process continues the same trace instead of starting a fresh one.
3. **Export** finished spans to something that stitches them back together by trace ID.
4. **Decide what to keep**, because storing every span of every request gets expensive.

The rest of this post does each job in .NET. The jobs are the same in Go, Java, or Python; only the type names change.

You also won't write most of your spans. In a typical trace they come from three places:

- **Library instrumentation.** ASP.NET Core, `HttpClient`, database clients, and many message brokers create spans for their own work. This is most of the waterfall.
- **Zero-code instrumentation.** Tools that add spans without changing your code: the [OpenTelemetry .NET automatic instrumentation](https://github.com/open-telemetry/opentelemetry-dotnet-instrumentation) agent, or [OpenTelemetry eBPF Instrumentation](https://github.com/open-telemetry/opentelemetry-ebpf-instrumentation), which watches network calls from the Linux kernel and is still pre-1.0. A service mesh like Istio can record a span for each hop at its proxy, but your app still has to copy the trace headers from the incoming request to its outgoing calls. The proxy can't guess which outgoing call belongs to which incoming one.
- **Manual spans.** The business operations only you know about, like `CreateOrder`.

The sensible order is: turn on library instrumentation, look at a real trace, then add manual spans where the waterfall has a long bar with no explanation. Writing manual spans first is how you end up with 47 spans and no database call.

## The .NET tracing API: System.Diagnostics

.NET had a type called `Activity` years before OpenTelemetry existed. Instead of adding a new `Span` type, the runtime aligned `Activity` with the OpenTelemetry model. So in .NET, a span is an `Activity`, and the [tracing API is part of the runtime](https://learn.microsoft.com/en-us/dotnet/core/diagnostics/distributed-tracing-concepts). The OpenTelemetry SDK listens to it, samples, and exports. The examples below target ASP.NET Core on .NET 10.

Here are the concepts, what each one is, and its .NET name:

| Concept         | What it is                                                                                                 | .NET name                                  |
| --------------- | ---------------------------------------------------------------------------------------------------------- | ------------------------------------------ |
| Tracer          | What your code asks for new spans. One per library or component.                                           | `ActivitySource`                           |
| Span            | One timed operation: name, start, end, parent. A bar in the waterfall.                                     | `Activity`                                 |
| Span kind       | What role the span plays: handling a request, calling out, sending or processing a message, or local work. | `ActivityKind`                             |
| Attributes      | Key-value facts about the whole span, like `order.id` or `http.response.status_code`.                      | `Activity.SetTag()`                        |
| Span event      | A timestamped note inside a span. It has a moment, not a duration. A tick mark on the bar.                 | `ActivityEvent`, via `Activity.AddEvent()` |
| Span link       | A pointer to a related span that isn't the parent, often in another trace.                                 | `ActivityLink`                             |
| Status          | Whether the operation failed: Unset, Ok, or Error.                                                         | `Activity.SetStatus()`                     |
| Span context    | The IDs another process needs to continue the trace: trace ID, span ID, flags. What `traceparent` carries. | `ActivityContext`                          |
| Tracer provider | The SDK part that listens to sources, samples, and exports.                                                | `AddOpenTelemetry().WithTracing(...)`      |

The pair people mix up is `Activity` and `ActivityEvent`, because the names don't help. An `Activity` is the bar: `payment.charge` took 4 seconds. An `ActivityEvent` is a tick mark on that bar: "retry scheduled" happened about 3 seconds in. If it has a duration and could have children, it's an activity. If it's a moment worth noting, it's an event.

`Activity.Current` flows across `await` and is the default parent when you start another activity. In an ASP.NET Core handler, that usually means your custom span is a child of the incoming request span without you passing an ID around.

### ActivitySource: declaring your tracer

An `ActivitySource` is the entry point for creating spans (activities). Like `Meter` in the metrics world, you give it a name that identifies your component:

```cs file="Diagnostics/ServiceTracing.cs"
using System.Diagnostics;

public static class ServiceTracing
{
    public const string SourceName = "MyCompany.OrderService";

    public static readonly ActivitySource Source = new(SourceName, "1.0.0");
}
```

The `ActivitySource` name identifies the code producing the spans, not the deployed service. Register it with `AddSource`, like you registered a `Meter` in Part 2. Use `OTEL_SERVICE_NAME` to tell your backend which service emitted the telemetry.

:::warning[If your spans are not appearing]
Check that you added `.AddSource(ServiceTracing.SourceName)` in your OTel configuration. This is the tracing equivalent of forgetting `.AddMeter()` for metrics. Ask me how I know.
:::

### Activity: creating and populating a span

```cs file="Services/OrderService.cs"
using System.Diagnostics;

public class OrderService
{
    private readonly PaymentClient _paymentClient;
    private readonly IOrderRepository _repository;

    public OrderService(
        PaymentClient paymentClient,
        IOrderRepository repository)
    {
        _paymentClient = paymentClient;
        _repository = repository;
    }

    public async Task<Order> CreateOrderAsync(
        CreateOrderRequest request, CancellationToken cancellationToken)
    {
        using var activity = ServiceTracing.Source.StartActivity(
            "CreateOrder",
            ActivityKind.Internal);

        activity?.SetTag("order.region", request.Region);
        activity?.SetTag("order.item_count", request.Items.Count);

        var order = await _repository.CreateAsync(request, cancellationToken);

        activity?.SetTag("order.id", order.Id);
        activity?.AddEvent(new ActivityEvent("order.created"));

        var payment = await _paymentClient.ChargeAsync(order, cancellationToken);
        if (!payment.Succeeded)
        {
            activity?.AddEvent(new ActivityEvent("payment.declined"));
        }

        return order;
    }
}
```

A few things to notice:

1. **`using var activity`** — disposal ends the span, including on an exception. Otherwise, you have a start time and a cliffhanger.

2. **The null-conditional `activity?.`** — `StartActivity` can return `null` when no listener is interested or sampling asks for no activity. It can also return an activity that carries context but isn't recording details. Use `activity?.IsAllDataRequested == true` before building expensive attributes or events.

3. **An event is not a failure status.** Here a declined payment is an expected result and the operation still returns an order. If the operation itself fails, mark that span as an error (see [Status codes](#status-codes)).

### ActivityKind: what is this span doing?

| Kind         | Use when                                                   |
| ------------ | ---------------------------------------------------------- |
| **Internal** | Work within your service that is not a remote call         |
| **Server**   | Handling an incoming request (e.g., your API endpoint)     |
| **Client**   | Making an outgoing request (e.g., calling another service) |
| **Producer** | Sending a message to be processed asynchronously           |
| **Consumer** | Processing a message from a queue                          |

Most of the time, ASP.NET Core instrumentation creates `Server` spans for your incoming requests, and `HttpClient` instrumentation creates `Client` spans for your outgoing calls. Your custom spans for business logic are usually `Internal`.

Getting the kind right matters because tracing backends use it to render the waterfall correctly and to understand service dependencies. If everything is `Internal`, tools cannot distinguish "called another service" from "did some local computation."

### ActivityEvent: timestamped annotations

Events are like log entries attached to a span. They record that something notable happened at a specific point during the span's lifetime:

```cs
activity?.AddEvent(new ActivityEvent("cache.miss", tags: new ActivityTagsCollection
{
    { "cache.store", "redis-primary" }
}));
```

Use events for things that are interesting but do not deserve their own span. A cache miss, a retry attempt, a validation error, a feature flag evaluation. They add context to the span's story without exploding your span count.

Events are not a substitute for logs. They are lightweight annotations within a span. If you need full-text searchability, log levels, or separate retention policies, log it. If you need "this happened at this moment within this operation," use an event.

### ActivityLink: connecting related traces

An activity has one parent, which is not much help when a worker pulls a batch of ten messages produced by ten different requests. Create one span for processing the batch and link it to each message's extracted creation context:

```cs
var links = producerContexts
    .Select(context => new ActivityLink(context))
    .ToArray();

using var activity = ServiceTracing.Source.StartActivity(
    "process orders.created",
    ActivityKind.Consumer,
    parentContext: default,
    links: links);
```

Pass only valid contexts and add the links when starting the span so samplers can see them. With no ambient activity this starts a new trace; otherwise it uses the ambient parent. Picking the first message as the parent would make a tidy tree and a misleading one.

## Span design: what deserves its own span?

A span earns its place if you would want to see that work separately during an incident. One span per request tells you it's slow. One per method tells you the names of all your methods. You probably wanted something in between.

### Things that deserve their own span

- **Outbound HTTP calls.** This is where you see cross-service latency. Start with the client instrumentation.
- **Database queries.** At least for operations that might be slow or fail.
- **Cache operations.** Especially if you want to see hit/miss patterns in the trace.
- **Message publish/consume.** So you can follow work across async boundaries.
- **Significant business operations.** "Process order," "validate inventory," "calculate pricing." Things you would explain to a new team member as distinct steps.
- **External API calls.** Payment providers, email services, anything where latency is unpredictable.

### Things that do NOT deserve their own span

- **Every method call.** Your trace should not be a stack trace with timestamps.
- **Trivial in-memory operations.** Calculating a total, mapping DTOs, string formatting. If it takes microseconds, it does not need instrumentation.
- **Already-instrumented operations.** ASP.NET Core and `HttpClient` have built-in activities, and database instrumentation can capture queries for supported providers. Check what your pipeline actually collects before adding another span for the same call.
- **Loop iterations.** If you process 1000 items in a loop, create one span for "process batch" with an attribute for the count. Do not create 1000 child spans.

### The "would I want to see this in the waterfall?" test

Before adding a span, ask what you'd do differently if you saw it in a slow trace. If the answer is "scroll past it," leave it out.

### Naming spans

Span names should be low-cardinality and descriptive:

| Good                           | Bad                                     | Why                                                    |
| ------------------------------ | --------------------------------------- | ------------------------------------------------------ |
| `POST /api/orders`             | `POST /api/orders/ord_abc123`           | IDs in span names create cardinality bombs             |
| `OrderService.CreateOrder`     | `CreateOrder for customer cust_42`      | Dynamic values go in attributes, not names             |
| `SELECT orders`                | `SELECT * FROM orders WHERE id = 'abc'` | Full queries create unbounded cardinality              |
| `payment.charge`               | `doTheThing`                            | Names should mean something to someone reading a trace |
| `inventory.check-availability` | `Step 3`                                | Generic names are useless when you have 20 spans       |

Treat span names like metric dimensions: use stable operation names or route templates, not literal URLs or IDs.

Why it matters: backends group spans by name. That grouping powers the operation list in the UI, per-operation latency percentiles, and in many tools the metrics generated from your spans. Put an order ID in the name and every group has one member. Percentiles over one request aren't percentiles, the operation dropdown gets a million entries, and any backend that turns span names into metric series bills you for each of them. It's the [cardinality trap from Part 2](/blog/posts/observability-02-metrics) again, but this time it starts in the trace.

If a per-request value is worth keeping and approved for telemetry, put it in an attribute, not the name.

## Propagation: how trace context crosses boundaries

Propagation is getting the trace context from one process to the next. Without it, each service starts its own trace and you are back to matching timestamps, now in a different tool.

### W3C Trace Context

The standard way to propagate trace context over HTTP is the [W3C Trace Context](https://www.w3.org/TR/trace-context/) specification. It defines two headers:

```http
traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01
tracestate: congo=t61rcWkgMzE
```

The `traceparent` header contains:

- Version (`00`)
- Trace ID (32 hex characters)
- Parent Span ID (16 hex characters)
- Trace flags (`01` here has the sampled bit set)

The `tracestate` header carries vendor-specific context. Most of the time you can ignore it.

On modern .NET, the default `HttpClient` transport propagates W3C context; it doesn't need `IHttpClientFactory` for that. ASP.NET Core reads the incoming context and uses it to parent its request activity. Since .NET 9, `HttpClient` also emits standard span attributes natively. Keep [`.AddHttpClientInstrumentation()`](https://github.com/open-telemetry/opentelemetry-dotnet-contrib/tree/main/src/OpenTelemetry.Instrumentation.Http) in this setup for OpenTelemetry SDK integration, including its propagation, filtering, and enrichment. Forwarding a header and exporting a span are two separate jobs.

```cs file="Services/PaymentClient.cs"
using System.Diagnostics;
using System.Net.Http.Json;

public class PaymentClient
{
    private readonly HttpClient _httpClient;

    public PaymentClient(HttpClient httpClient)
    {
        _httpClient = httpClient;
    }

    public async Task<PaymentResult> ChargeAsync(
        Order order, CancellationToken cancellationToken)
    {
        // This is a business span. HttpClient instrumentation will create
        // the actual outbound HTTP client span as its child.
        using var activity = ServiceTracing.Source.StartActivity(
            "payment.charge",
            ActivityKind.Internal);

        using var response = await _httpClient.PostAsJsonAsync("/api/payments", new
        {
            OrderId = order.Id,
            Amount = order.Total,
            Currency = order.Currency
        }, cancellationToken);

        // This API returns a decision in a 2xx body, even for a declined payment.
        response.EnsureSuccessStatusCode();
        var result = await response.Content.ReadFromJsonAsync<PaymentResult>(cancellationToken)
            ?? throw new InvalidOperationException("Empty payment response");

        activity?.SetTag("payment.succeeded", result.Succeeded);
        return result;
    }
}
```

Register the typed client in `Program.cs` and set `PaymentService:BaseAddress` to the payment service's URL (or use the `PaymentService__BaseAddress` environment variable):

```cs
builder.Services.AddHttpClient<PaymentClient>(client =>
{
    var address = builder.Configuration["PaymentService:BaseAddress"]
        ?? throw new InvalidOperationException("Set PaymentService:BaseAddress.");
    client.BaseAddress = new Uri(address, UriKind.Absolute);
});
```

Keep `payment.charge` if it describes business work around the HTTP call, but don't add another `Client` span for the same request. The transport already filled out that form. The retry in the opening trace happened inside the payment service; this client doesn't add a retry policy. Don't retry a charge unless the provider can deduplicate it.

### Propagation across message queues

Check what your broker client or messaging framework already does before adding spans or headers. The [RabbitMQ .NET client](https://github.com/rabbitmq/rabbitmq-dotnet-client/tree/main/projects/RabbitMQ.Client.OpenTelemetry), for example, has tracing and propagation support. If your adapter doesn't handle propagation, inject context on send and extract it on receive.

The two fragments below use an adapter that maps string headers to the broker's metadata. For a single-message worker with no other ambient parent, they use the send span as the parent. [The messaging conventions](https://opentelemetry.io/docs/specs/semconv/messaging/messaging-spans/) recommend links as the default, especially for batches or when processing already has another parent.

```cs file="Infrastructure/MessagePublisher.cs"
using System.Diagnostics;
using OpenTelemetry.Context.Propagation;

public class MessagePublisher
{
    private static readonly TextMapPropagator Propagator =
        new TraceContextPropagator();

    public async Task PublishAsync<T>(string topic, T message)
    {
        using var activity = ServiceTracing.Source.StartActivity(
            $"send {topic}",
            ActivityKind.Producer);

        var headers = new Dictionary<string, string>();

        Propagator.Inject(
            new PropagationContext(Activity.Current?.Context ?? default, default),
            headers,
            static (carrier, key, value) => carrier[key] = value);

        activity?.SetTag("messaging.system.name", "rabbitmq");
        activity?.SetTag("messaging.destination.name", topic);
        activity?.SetTag("messaging.operation.type", "send");

        await InternalPublishAsync(topic, message, headers);
    }
}
```

```cs file="Infrastructure/MessageConsumer.cs"
using System.Diagnostics;
using OpenTelemetry.Context.Propagation;

public class MessageConsumer
{
    private static readonly TextMapPropagator Propagator =
        new TraceContextPropagator();

    public async Task HandleMessageAsync<T>(T message, IDictionary<string, string> headers)
    {
        var parentContext = Propagator.Extract(
            default,
            headers,
            static (carrier, key) =>
                carrier.TryGetValue(key, out var value)
                    ? new[] { value }
                    : Enumerable.Empty<string>());

        using var activity = ServiceTracing.Source.StartActivity(
            "process orders.created",
            ActivityKind.Consumer,
            parentContext: parentContext.ActivityContext);

        activity?.SetTag("messaging.system.name", "rabbitmq");
        activity?.SetTag("messaging.destination.name", "orders.created");
        activity?.SetTag("messaging.operation.type", "process");

        await ProcessAsync(message);
    }
}
```

Use a stable destination such as `orders.created`, not a per-order topic, in the span name. The publisher injects `Activity.Current` so propagation still works if no producer span is created but an upstream activity is active. Without valid headers, this worker starts a new trace. The propagator handles `traceparent` and `tracestate`, deliberately leaving out baggage. Baggage crosses service boundaries too; don't use it to carry secrets or personal data.

:::warning[The propagation gap]
If the next service starts a different trace, inspect what crossed the boundary. If the IDs match but a span is missing, check instrumentation, sampling, and export. The header can make it across even if the span doesn't.
:::

### What about gRPC?

`Grpc.Net.Client` uses `HttpClient`, so W3C context can travel in the underlying HTTP/2 headers. That's separate from recording RPC-specific spans. If you need those, [`OpenTelemetry.Instrumentation.GrpcNetClient`](https://github.com/open-telemetry/opentelemetry-dotnet-contrib/tree/main/src/OpenTelemetry.Instrumentation.GrpcNetClient) is prerelease. Its docs explain how to keep the gRPC span without also recording the underlying HTTP span.

## Adding context to spans: attributes, events, and status

A span can tell you that a query took three seconds. A few useful attributes tell you which operation and table to investigate. You don't need a copy of the customer record to get there.

### Attributes (tags)

Attributes are key-value pairs that describe what a span did. Let the instrumentation put `http.response.status_code` on the HTTP span and `db.system.name` on the database span. Those names come from the [OpenTelemetry semantic conventions](https://opentelemetry.io/docs/specs/semconv/).

On `CreateOrder`, set business attributes and give them a consistent namespace:

```cs
// Good: namespaced, consistent
activity?.SetTag("order.id", order.Id);
activity?.SetTag("order.region", request.Region);
activity?.SetTag("order.item_count", request.Items.Count);

// Bad: inconsistent naming
activity?.SetTag("OrderId", order.Id);           // PascalCase?
activity?.SetTag("region", request.Region);     // whose region?
activity?.SetTag("Count", request.Items.Count);  // count of what?
```

An opaque `order.id` can be useful on a span without creating a time series per order. That doesn't make it free: some backends index span attributes or turn them into metric dimensions. Keep only what you'll query, and check retention and access rules. Don't collect credentials, payment details, request bodies, or personal identifiers by default.

### Events

A retry event can explain the empty stretch between payment attempts. It takes one timestamp and a couple of fields, not another span:

```cs
activity?.AddEvent(new ActivityEvent("retry", tags: new ActivityTagsCollection
{
    { "retry.attempt", 2 },
    { "retry.reason", "timeout" },
    { "retry.delay_ms", 400 }
}));
```

### Status codes

Leave status alone on success. If this operation fails, mark its span and let the exception reach the caller:

```cs
try
{
    await DoWorkAsync(cancellationToken);
}
catch (Exception ex) when (ex is not OperationCanceledException
    || !cancellationToken.IsCancellationRequested)
{
    activity?.SetStatus(ActivityStatusCode.Error);
    activity?.SetTag("error.type", ex.GetType().FullName);
    throw;
}
```

Log exception details once, where you handle the failure, with trace context. If your tracing backend needs an exception event and it's safe to include the details, .NET 9+ has [`activity?.AddException(ex)`](https://learn.microsoft.com/en-us/dotnet/api/system.diagnostics.activity.addexception?view=net-10.0). It records the message and stack trace, not just the type. Don't copy the exception into every parent span, or mark the overall call as failed when a retry recovered.

:::info[Status semantics]
`Unset` is the normal status for success, `Error` marks a failed operation, and `Ok` is an explicit success override you rarely need. In the [HTTP conventions](https://opentelemetry.io/docs/specs/semconv/http/http-spans/#status), a 404 normally leaves the server span unset but marks the client span as an error. A 5xx is an error on both sides. A card decline in a valid response is a business outcome, not proof that the HTTP request failed.
:::

## How to mess up traces (a field guide)

Like the [metrics mess-ups](/blog/posts/observability-02-metrics) in Part 2, most tracing mistakes are easy to recognise after you've paid for them.

### The "trace everything" trap

Someone reads the tracing documentation and decides that every method should have a span. The order creation endpoint now has 47 spans. The waterfall is so tall you need to scroll. Most of the spans are 0ms or 1ms. The one span that actually matters, the slow database call, is somewhere in the middle of the pile.

**The fix:** keep the database span and the business operation around it. A stack trace with a storage bill isn't the goal.

### Missing propagation (the silent killer)

Your traces look fine within a single service. Beautiful, even. But they stop at the service boundary. Each service has its own disconnected traces, and you are back to correlating by timestamps and prayers.

This happens when:

- A reverse proxy or API gateway strips the `traceparent` header
- A non-standard transport or a custom handler doesn't forward trace context
- Message queue publishing does not inject trace context into message headers
- A legacy service in the middle does not understand W3C Trace Context

**The fix:** for a parent-child handoff, check that the trace ID matches on both sides. For a linked handoff, look for the producer span's ID in the consumer's links. Different trace IDs aren't a problem in that second case. If the expected relationship is missing, check one boundary at a time.

### Meaningless span names

```
Internal
Internal
Internal
  Internal
    Internal
  Internal
Internal
```

Congratulations, your waterfall is a list of `Internal` spans because someone used `ActivityKind` as the span name, or used autogenerated names that say nothing about what is happening. Span names should tell you what the span _does_, not what it _is_.

Equally unhelpful:

```
DoWork
Process
Handle
Execute
Run
```

These are method names that someone converted to span names without thinking about whether they communicate anything to the person who will read the trace at 3 AM during an incident.

**The fix:** name spans as `{verb} {noun}` or `{component}.{operation}`. "CreateOrder," "payment.charge," "inventory.check-availability." Something a human can read and immediately understand without cross-referencing the source code.

### The "spans are logs" misunderstanding

This one comes in two flavours, and both forget [the difference between a moment and an interval](#a-log-line-vs-a-span-or-why-correlation-ids-arent-enough).

**Flavour one: spans as a logging API.** Every log statement becomes an `AddEvent` call. Spans pile up dozens of events, the trace viewer becomes a log viewer with extra steps, and the actual value of tracing (timing, hierarchy, dependencies) is buried under notes. Span events also live and die with the span: if the trace is sampled out, every one of those "log lines" goes with it.

**Flavour two: logs as a tracing API.** The team decides the correlation ID already covers tracing, so they log "calling payment" and "payment returned" around every call and compute durations in queries. It works until a call runs in parallel, or a retry happens inside a library, or time disappears between two services. That's exactly when you needed it.

**The fix:** spans for work with a duration, events for moments that explain a span, logs for everything you'd want to search for on its own. If it has a beginning and an end and you'd want to see it in the waterfall, it's a span. The details still go in a log line with the trace ID on it.

### Sampling regret

You record every trace, push them all to your backend, and the monthly bill arrives with a number that makes the CFO ask about your department. So you switch to keeping 10% of traces, chosen at random when each request starts. The next rare failure is in the 90% you threw away. The sample was fair. The on-call engineer may have a different word for it.

**The fix:** decide what you need to keep before you decide how much to drop. [Sampling](#sampling-which-traces-you-keep) has its own section below.

### Ignoring async gaps

The API sends a message and the worker processes it. Depending on the instrumentation, the consumer is either in the same trace or linked from another one. Neither span's duration measures the time the message spent waiting in the queue.

If you only look at span duration, you see "publish took 8 ms" and "process took 200 ms." You don't see the 30 seconds the message spent waiting in the queue, which is the actual problem. The customer's order took 30,208 ms end to end. Your spans account for 208 ms of it.

**The fix:** use the broker's enqueue timestamp if it provides one. Otherwise, a publisher timestamp gives an estimate that depends on clock sync and may include transport or retry time. Use an application attribute, and don't record a negative duration as if it were real:

```cs
var wait = DateTimeOffset.UtcNow - envelope.EnqueuedAtUtc;
if (wait >= TimeSpan.Zero)
{
    activity?.SetTag("order.queue.wait_ms", wait.TotalMilliseconds);
}
```

This assumes `EnqueuedAtUtc` is a validated timestamp from your broker adapter. If you need to alert on queue delay, record a histogram or use broker metrics too. Not every slow message will have a stored trace.

## Where OpenTelemetry fits

OpenTelemetry has appeared in every post in this series, mostly as a package name you were told to install. Now that all three signals are in play, it's worth explaining what it actually is.

OpenTelemetry (OTel) is an open standard for producing and moving telemetry, plus the code that implements it. It's a [CNCF](https://www.cncf.io/projects/opentelemetry/) project. It is not a backend: it doesn't store anything or draw any graphs. It has a few parts:

- **APIs and SDKs** for each language. In .NET, the API is mostly the runtime itself: `ActivitySource` for traces, `Meter` for metrics, `ILogger` for logs. The OTel SDK listens to them, samples, batches, and exports.
- **Semantic conventions.** Agreed names like `http.response.status_code` and `db.system.name`, so every tool knows what an attribute means without a mapping spreadsheet.
- **OTLP.** One protocol for sending traces, metrics, and logs.
- **The Collector.** A separate process that receives telemetry, filters and samples it, and forwards it to one or more backends.
- **Context propagation.** The W3C `traceparent` header by default, which we covered above.

Why it's worth the packages:

- **Instrument once, pick a backend later.** Moving from Jaeger to Azure Monitor, Grafana, or Honeycomb is an exporter or Collector change, not a rewrite of every span in your code.
- **Libraries instrument themselves.** Because the API is standard (and in .NET, built into the runtime), `HttpClient`, ASP.NET Core, and many database and messaging clients emit spans without vendor plugins.
- **The signals share context.** The trace ID on a log line, the exemplar on a metric, and the span in the waterfall are the same ID because one system produced all three.

The costs are real too. There are a lot of packages at different maturity levels (this post links to a few prereleases). Semantic conventions still rename attributes as they stabilise. And the Collector is one more service to run, patch, and size.

:::info[The OTel thread, tied off]
If you've been following along, OpenTelemetry has now shown up in logs, metrics, and traces. Part 1 called it the glue, and this is the post where it finally holds something together.

The Collector, OTLP, semantic conventions, and running all of it in production could fill their own post. If you'd read that, let me know in the comments.
:::

## Wiring up OpenTelemetry for tracing

Like metrics in Part 2, configure OpenTelemetry at service startup. Start with the ASP.NET Core and HTTP client packages; add SqlClient instrumentation if you use SQL Server through `Microsoft.Data.SqlClient` or `System.Data.SqlClient`.

:::info[Packages for tracing]

```bash
dotnet add package OpenTelemetry.Extensions.Hosting
dotnet add package OpenTelemetry.Instrumentation.AspNetCore
dotnet add package OpenTelemetry.Instrumentation.Http
dotnet add package OpenTelemetry.Instrumentation.SqlClient
dotnet add package OpenTelemetry.Exporter.OpenTelemetryProtocol
```

:::

```cs file="Program.cs"
using OpenTelemetry.Trace;

builder.Services.AddOpenTelemetry()
    .WithTracing(tracing =>
    {
        tracing
            // Incoming HTTP requests (creates Server spans)
            .AddAspNetCoreInstrumentation()
            // Outgoing HTTP calls (creates Client spans)
            .AddHttpClientInstrumentation()
            // SQL Server queries (omit for other database providers)
            .AddSqlClientInstrumentation()
            // Your custom ActivitySources
            .AddSource(ServiceTracing.SourceName)
            // Export via OTLP
            .AddOtlpExporter();
    });
```

This registers the spans you want, but it doesn't start an OTLP receiver. Point the exporter at a running Collector or compatible backend. For a first local check without either, install `OpenTelemetry.Exporter.Console` and use `.AddConsoleExporter()` instead of `.AddOtlpExporter()` in this trace-only example.

:::warning[About SQL text]
[Current SqlClient instrumentation](https://github.com/open-telemetry/opentelemetry-dotnet-contrib/tree/main/src/OpenTelemetry.Instrumentation.SqlClient) can emit `db.query.text`. Parameter values are opt-in. Prefer parameterized SQL, inspect what your client and instrumentation versions actually emit, and drop fields your team shouldn't store.
:::

### The complete picture: metrics AND tracing

If you're starting from Part 2, replace its signal-specific `.AddOtlpExporter()` with `.UseOtlpExporter()` rather than adding both. The shared registration configures OTLP for traces, metrics, and `ILogger` records that reach the OpenTelemetry logging provider. It doesn't redirect Serilog sinks. On .NET 10, replace Part 2's `.AddRuntimeInstrumentation()` with a direct subscription to the built-in `System.Runtime` meter:

```cs file="Program.cs"
using OpenTelemetry;
using OpenTelemetry.Metrics;
using OpenTelemetry.Trace;

builder.Services.AddOpenTelemetry()
    .UseOtlpExporter()
    .WithMetrics(metrics =>
    {
        metrics
            .AddAspNetCoreInstrumentation()
            .AddHttpClientInstrumentation()
            .AddMeter("System.Runtime", ServiceMetrics.MeterName);
    })
    .WithTracing(tracing =>
    {
        tracing
            .AddAspNetCoreInstrumentation()
            .AddHttpClientInstrumentation()
            .AddSqlClientInstrumentation()
            .AddSource(ServiceTracing.SourceName);
    });
```

One registration, separate pipelines. Metrics and traces can share a Collector endpoint even if the Collector sends them to different backends.

### Configuring the OTLP exporter

The [.NET OTLP exporter](https://github.com/open-telemetry/opentelemetry-dotnet/tree/main/src/OpenTelemetry.Exporter.OpenTelemetryProtocol) defaults to gRPC on `http://localhost:4317`. In production, set the Collector or backend endpoint explicitly. These are environment variables, not lines to paste into `Program.cs`:

```dotenv
OTEL_EXPORTER_OTLP_ENDPOINT=https://otel-collector.internal:4317
OTEL_EXPORTER_OTLP_PROTOCOL=grpc
OTEL_SERVICE_NAME=order-service
```

For HTTP/protobuf, use `http/protobuf` and the receiver's HTTP endpoint (conventionally port `4318`). The shared `OTEL_EXPORTER_OTLP_ENDPOINT` is a base URL; the exporter appends `/v1/traces`, `/v1/metrics`, or `/v1/logs` as needed. If you set a signal-specific variable such as `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, give it the full URL including `/v1/traces`. Set a different `OTEL_SERVICE_NAME` for each service, not for each replica.

### Filtering noisy spans

Routine probes can drown out application traffic. If you already monitor their health separately, replace the tracing registration's `.AddAspNetCoreInstrumentation()` with a filter:

```cs
.AddAspNetCoreInstrumentation(options =>
{
    options.Filter = httpContext =>
    {
        // Don't trace health checks or metrics endpoints
        var path = httpContext.Request.Path;
        return !path.StartsWithSegments("/health")
            && !path.StartsWithSegments("/metrics")
            && !path.StartsWithSegments("/ready");
    };
})
```

The filter is for inbound ASP.NET Core traces, not for the corresponding metrics or logs. Leave a probe in if you use its traces to diagnose failures.

### Check one request before rolling it out

For a local viewer, start the [standalone Aspire dashboard](https://aspire.dev/dashboard/standalone/) with `aspire dashboard run`. With both services running locally, point their OTLP/gRPC exporters at `http://localhost:4317`, give them different `OTEL_SERVICE_NAME` values, and open the dashboard link printed in the terminal.

1. In a dev environment, sample everything and send one request from the order service to the payment service.
2. Verify that the client span and downstream server span share a trace ID and that the server span's parent ID is the client span's ID.
3. If the route publishes a message, let the worker process it. Check the same trace ID and parent relationship for the single-message example, or look for the producer span in the consumer's links if you use links.

If IDs match but spans aren't visible, check `AddSource`, sampling and filters, then the Collector endpoint and export errors. Looking at the app's logs first is allowed. No one will revoke your tracing badge.

## Sampling: which traces you keep

A busy service handles thousands of requests a second, and each request might produce twenty spans. Storing all of them is usually the biggest line on the tracing bill. Sampling means keeping some traces and dropping the rest. It looks like a cost setting, but what you're actually choosing is which questions you can still answer during the next incident.

### Three rules

**1. Keep or drop whole traces, not spans.** A trace with half its spans missing is worse than no trace. It looks like a propagation bug, and someone will spend an afternoon looking for one. Every service has to make the same decision for the same trace.

**2. A head-sampling decision travels with the request.** The last field in `traceparent` holds the flags, and `01` means "sampled." The .NET SDK's default sampler is `ParentBased(AlwaysOn)`: the service that starts the trace decides, and every service after it follows the flag it receives. A request that wasn't sampled still carries its trace ID through every service and onto every log line. You'll find the ID in a log, search for the trace, and get nothing. That's sampling, not a bug.

Tail sampling, covered next, works differently. The Collector decides after the request is over, so that decision never appears in `traceparent`. Every service sends its spans, and the Collector keeps or drops the whole trace afterwards.

**3. Sample traces, not metrics.** The request rate, error rate, and latency histograms from Part 2 count every request, so alerts and SLOs should come from them. Traces explain individual requests. If you count errors from traces kept at 10%, you're doing arithmetic on a guess.

### Head sampling vs tail sampling

There are two places to make the decision:

|                         | Head sampling                                              | Tail sampling                                                                |
| ----------------------- | ---------------------------------------------------------- | ---------------------------------------------------------------------------- |
| **Where**               | In the SDK, when the root span starts                      | In the Collector, after the trace's spans arrive                             |
| **What it knows**       | Trace ID, route, headers: whatever exists at the start     | The whole trace: duration, errors, every service involved                    |
| **"Keep every error"?** | Can't. It decides before the error happens                 | Yes                                                                          |
| **Cost**                | Cheap. Dropped spans never leave the app                   | Every span is sent to the Collector and held in memory                       |
| **Catch**               | Rare failures are kept at the same rate as everything else | Needs a decision window, memory, and all of a trace's spans on one Collector |

Head sampling can't know whether a request will fail. If it could predict the future, we'd use it for sprint planning instead.

### A reasonable progression

1. **Keep everything** while traffic is low and the bill is fine. That's the default, and it's the right one more often than people admit.
2. **Head-sample when volume becomes a problem**, and accept that rare errors get sampled away too. A custom sampler can keep more of what you can identify at the start, like checkout routes or a canary deployment.
3. **Tail-sample when you need every error and slow request**, plus a small share of everything else.

You can combine 2 and 3: head-sample at 50% to halve the network traffic, then tail-sample what arrives. Just remember the Collector can only keep errors from the half it received.

### Head sampling in .NET

Set the sampler on the tracing builder:

```cs
.SetSampler(new ParentBasedSampler(
    new TraceIdRatioBasedSampler(0.1))) // keep 10% of new traces
```

`TraceIdRatioBasedSampler` decides from the trace ID itself, so the decision is repeatable for the same trace. `ParentBasedSampler` applies that ratio only when a trace starts. When a request arrives with a parent, it follows the parent's flag, so a trace kept at the edge stays complete downstream.

For development, sample everything:

```cs
.SetSampler(new AlwaysOnSampler())
```

Links don't pass the decision on. If the queue consumer from earlier starts a new trace and links to the producer, the sampler evaluates the consumer trace on its own. You can end up with the consumer trace kept and the producer trace dropped.

### Tail sampling in the Collector

Tail sampling happens in the Collector's [`tail_sampling` processor](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/processor/tailsamplingprocessor). The apps send everything; the Collector waits, looks at the whole trace, and decides:

```yaml
processors:
  tail_sampling:
    decision_wait: 10s
    policies:
      - name: keep-errors
        type: status_code
        status_code: { status_codes: [ERROR] }
      - name: keep-slow
        type: latency
        latency: { threshold_ms: 2000 }
      - name: some-of-the-rest
        type: probabilistic
        probabilistic: { sampling_percentage: 5 }
```

A trace is kept if any policy says so. This config keeps every failed trace, every trace over two seconds, and 5% of the rest.

A few things to plan for:

- **One trace, one Collector.** Every span of a trace has to reach the same Collector instance. With more than one, put a layer of Collectors with the [load-balancing exporter](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/loadbalancingexporter) in front, routing by trace ID.
- **The wait is a guess.** `decision_wait` is how long the Collector waits before deciding. Spans that arrive later miss the decision. A worker that runs minutes after the request won't fit in any sensible window, which is another reason to give it its own linked trace.
- **It can't recover what never arrived.** If the SDK already dropped spans with a head sampler, the Collector never sees them.

## Practical debugging with traces: reading the waterfall

Open a slow trace from the same route and time window as the latency alert. Here's what I'd check. Most of these are things a pile of correlated log lines can't show you, because they're about how operations relate in time.

### Finding the slow span

Open the waterfall and follow the work the response had to wait for. Start with long spans on that path. A long background call might be expensive without being responsible for this response, and nested or parallel spans can cover the same time. Look for:

- An outbound HTTP call to a slow dependency
- A database query doing a full table scan
- A retry loop waiting between attempts
- A synchronous call that should have been async

Start with the biggest bar on that path. It's a good first suspect, but check its children before you blame it.

### Finding the error

For failed requests, look for spans with error status (usually red). Follow the failure down from the request to the first failing dependency you can identify. An error on a single attempt doesn't make the whole request a failure; check whether a retry recovered.

Look at the error type, retry events, and logs with the same trace ID. If exception details were recorded as a span event, the event is named `exception`.

### Identifying parallelism issues

Use the start and end times, not the vertical order. If three calls are independent and the dependency can handle the concurrency, running them in parallel makes the elapsed time closer to the slowest call instead of the sum.

```
            Sequential (ms)    Parallel (ms)
Parent            0–900             0–300
  Call A          0–300             0–300
  Call B        300–600             0–300
  Call C        600–900             0–300
```

### Spotting unnecessary work

Traces also show work that shouldn't be happening at all. A "fetch user profile" span appearing twice in the same trace means someone calls the same service twice when they could reuse the result. A database span repeated inside a loop is usually an N+1 query. Neither one is a mystery once you see it. You just had no way to see it before.

### The "gap" problem

Sometimes the waterfall shows a gap: one child span ends, time passes, and the next one starts, with nothing covering the time in between. This usually means one of these:

- CPU-bound work between spans (computation that is not instrumented)
- GC pauses
- Thread pool starvation (waiting to get a thread to continue)
- Awaiting something that is not instrumented

If you see a 500 ms gap, check for uninstrumented work or compare it with the thread pool queue length from Part 2. A gap alone doesn't tell you what happened. Clock skew can also make cross-service spans appear out of order.

There's a second kind of gap: a client span that starts long before its server span. That's the [order summary](#the-same-request-twice) from earlier. The time went to the network, a proxy, or the connection pool, and no amount of logging inside either service would have shown it.

## The three pillars converge: logs, metrics, and traces unified

Having all three signals in the same tool is nice, but that's not the useful part. The useful part is starting from one signal and knowing exactly what to look up in the other two.

### How trace IDs appear in logs

When an `Activity` is active, your logs can carry its trace ID and span ID. Use `Serilog.AspNetCore` 10.x with a .NET 10 app. If you kept Part 1's `RenderedCompactJsonFormatter`, a current formatter already writes the IDs as `@tr` and `@sp`. For plain-text console logs, use `{TraceId}` and `{SpanId}` in the output template instead:

```cs file="Program.cs"
builder.Host.UseSerilog((context, configuration) =>
{
    configuration
        .ReadFrom.Configuration(context.Configuration)
        .Enrich.FromLogContext()
        .Enrich.WithProperty("Application", "OrderService")
        .WriteTo.Console(outputTemplate:
            "[{Level:u3}] {Message:lj} trace={TraceId} span={SpanId}{NewLine}{Exception}")
        .WriteTo.Seq("http://localhost:5341");
});
```

[Serilog 3.1 and later](https://github.com/serilog/serilog/releases/tag/v3.1.0) capture `TraceId` and `SpanId` from an active `Activity` without a custom enricher. The console template shows them explicitly; check that your deployed sink stores them as queryable fields.

Use the trace ID from a log to look up the request in your trace backend. If the trace was sampled out, you'll still have the log and its ID, but there won't be a waterfall waiting for you.

### How metrics correlate with traces

The connection between metrics and traces is more subtle. Metrics are aggregated (you lose individual request identity), but the relationship works in the other direction:

1. A metric alert fires: "p99 latency for POST /api/orders exceeded 2s"
2. You query your tracing backend: "show me traces for POST /api/orders where duration > 2s in the last 15 minutes"
3. You find the slow traces and see exactly where the time was spent

A p99 threshold is a good place to start an investigation and a poor thing to page on. [Part 4](/blog/posts/observability-04-alerts#the-percentile-with-nobody-behind-it) explains what to page on instead.

Some metrics pipelines carry [**exemplars**](https://opentelemetry.io/docs/languages/dotnet/metrics/exemplars/): individual measurements that can carry the active trace and span IDs without making those IDs metric labels. With compatible storage and a linked trace backend, Grafana can take you from a latency graph to one of those traces. An exemplar is a sample, not the trace that caused the p99. If the linked trace wasn't retained, query by route, time, and duration instead.

The correlation is:

- **Log → Trace:** via trace ID in log entry
- **Metric → Trace:** via exemplars or time-based query
- **Trace → Logs:** filter logs by the trace's trace ID
- **Trace → Metrics:** check if the trace's span attributes match any metric anomaly

## Wrapping up

Start with one route. Collect the framework spans, add a span for the business operation you actually care about, and verify one request at the next service or worker. Then try the investigation in reverse: find the slow route in metrics, open a trace, and look up its logs. If that works, you have something useful even if the dashboard has only one panel.

Next up: **[alerts](/blog/posts/observability-04-alerts)**. Now that we can see the problem, let's decide which ones deserve to wake somebody up.

:::info[Observability series]
This post is part of **Observability for Backend Engineers Who Don't Want Dashboard Theater**, a series about production visibility that tries very hard not to become a collection of expensive screenshots.

| Part | Post                                                                                  |
| ---- | ------------------------------------------------------------------------------------- |
| 1    | [Your Logs Are Lying to You](/blog/posts/observability-01-logs)                       |
| 2    | [Metrics: Because "It Feels Slow" Isn't an SLO](/blog/posts/observability-02-metrics) |
| 3    | **Traces: Following a Request Through the Haunted House** ← you are here              |
| 4    | [Alerts That Don't Make You Hate Your Phone](/blog/posts/observability-04-alerts)     |

:::

---

_This is Part 3 of the [Observability for Backend Engineers](/blog/tags/observability-for-backend-engineers) series._
