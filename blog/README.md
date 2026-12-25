# Did your LLM provider serve the model you paid for?

You rerun a prompt that worked yesterday. The answer is shorter, the code fails, and the bill still says you used the expensive model. Did your provider quietly switch you to a cheaper one?

A bad answer can start that argument. What could settle it? We built FlashProve Serve so a customer can keep a signed receipt and check a specific decision after the reply arrives.

We ran a controlled experiment on our own infrastructure. We changed **“3 plus 4 equals 7”** to **“3 plus 4 equals 8”** before signing. The signature checked out. FlashProve 2’s whole-reply rule called it consistent. At the disputed position, the committed model would have chosen **7**.

The verifier never adds three and four. It checks the model’s choice. That same question makes sense for a price on an invoice or an argument to a function. You can [verify the edited receipt in Chrome](https://s-jol.github.io/FlashProve-Serve/demo/index.html#verify).

![One signed reply checked as a whole, as a visible body, and at a single position.](assets/token.png)

*The reply had 140 tokens, 129 of them private. Each `G` bounds the sum of per-token gaps after clipping each at 2.75 nats. The units are 1/1024 nat. Only the zero on the alternative settles this dispute.*

## Can I check an OpenAI or Anthropic call today?

Only if the provider offers this kind of receipt and commits to a model in advance. An ordinary chat transcript lacks the evidence this verifier needs. We tested open models. We have no evidence here that either company downgraded a request.

## What a customer keeps

The application sends one ordinary streaming Chat Completions request. A participating provider signs the response and commits to the private inputs. A customer-side adapter checks the receipt and stores it. Only after delivery does the customer decide which receipts to challenge. The application can also ask for a check later using a request ID.

The provider needs to cooperate. It keeps the material needed to answer a challenge. The customer needs a trusted model commitment in advance. A model name returned by the same endpoint cannot do that job.

We built FlashProve Serve to make the proof about the answer the customer received. The signed record fixes the prefix, including the private reasoning. For an undisputed answer we ask whether the model would choose every ordinary visible token. When a quick search suggests a disagreement, we ask about two choices at a single position.

The search gets no vote in the verdict. A different token with a verified zero bound establishes a mismatch at that prefix. The bound on the delivered token determines whether we escalate or leave the mismatch for review. A loose bound can leave a case unresolved.

## What the whole reply already tells us

We collected 256 signed SDK responses, selected 60 and found 58 with visible answers. We checked the same receipts under the original FL2 per-reply rule and under Serve. We changed the last digit in seven answers. In another eight we kept the 8B reasoning and half the answer, then let a 3B model finish. Six continuations changed the answer.

![Counts for 13 changed replies and 43 untreated controls under five different checks.](assets/matched.png)

*The two continuations with unchanged text are outside these columns. They both passed the exact body check. “Over limit” is one per-reply outcome. FL2’s group alarm policy is a separate procedure.*

Eleven of the thirteen changed replies passed as consistent, including all seven digit edits. On those eleven, Serve established a different token eleven times and escalated ten. Of 43 untreated controls, three had a certified disagreement and none triggered an alert. The deployed BF16 path and the committed integer reference can disagree.

There is a simpler way to get the same alert list here. FL2 already reports K, an upper bound on the number of large gaps. After the experiment we tried flagging every positive K. It picked the same twelve edits and no untreated controls. If a provider just needs a queue of cases to investigate, that is a useful place to start.

But K cannot tell the customer which token the model would have chosen. Even a positive K does not establish that a large gap occurred. On the thirteenth edit we could show an extra newline at the disputed position. The policy left it for review.

## What if the smaller model takes the entire request?

We used 40 new prompts in English and Chinese. Each went once to the advertised 8B backend and once to a 3B backend that produced the reply from its first token, including its own reasoning. We selected every receipt.

![Outcomes for 40 smaller-model routes and 40 advertised-model controls.](assets/routing.png)

*All 80 requests count. Three routed replies and two controls had no visible answer. The route labels come from the experiment log. The proofs check token choices.*

The whole-reply rule put 30 routed replies over the limit and called ten too short to tell. In those ten, Serve located eight disagreements and escalated six. Across all 40 routed calls there were 34 certified disagreements and 31 alerts. No 8B control alerted. Screening for positive K flagged every routed call and no controls.

Three routed answers matched the 8B model exactly given their private prefixes. And there were three pairs with identical visible text where the routed answer had a certified disagreement. In one pair both answers said the next number was 48. One had 58 private tokens and the other had 501.

That is the boundary of this contract. You learn what the model would choose given the prefix the provider committed to. You cannot infer which backend produced the bytes. If all you want is the same final text, a local disagreement can be irrelevant.

## The cost of asking later

We timed 80 direct vLLM calls and 80 signed SDK calls using the same input token IDs. The signed path delivered 7.0% fewer requests and 2.7% fewer generated tokens per second. Only 46 pairs had equal output lengths. In a separate comparison, turning on a 5% draw reduced observed throughput by 3.4% against signing alone. Those differences do not add up to a deployment estimate.

On one GPU we stopped generation for proving, using a single-GPU experimental (`unkept`) FL2 key whose schedule has no upstream Lean certification. The median time from receipt to verification in the sampling study was about 17 minutes. A useful production trial would meter a separate prover, include missed deadlines, and let an independent customer control the draw. We have yet to measure that setup.

[Read the paper](../paper/main.pdf) · [Replay the proofs](../online/STUDIES.md) · [Try one API call](../online/README.md) · [中文](zh.md)
