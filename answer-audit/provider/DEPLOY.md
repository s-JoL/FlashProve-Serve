# Split-Host vLLM Deployment Guide

This recipe runs a single-account deployment on two Linux hosts. Keep both endpoints on loopback and use private authenticated transport between hosts. Serve only synthetic prompts during evaluation. The operator has access to requests, hidden tokens and the signing key. See [INTEGRATION.md](INTEGRATION.md) for client setup, trust assumptions and offline verification.

## Inference host

Create a private working directory. Put the unpacked kit under provider/ and the original DeepSeek-R1-Distill-Llama-8B checkpoint under model/. Provision a new high-entropy vLLM secret in vllm.token, readable only by the account running the replica. Supply the same secret to the proof host through your secret manager. Provision a sha256sum manifest of the trusted original weights and configs as model.sha256, relative to model/. Keep an existing production instance running separately.

```sh
umask 077
python3.12 -m venv env
env/bin/python -m pip install 'vllm==0.35.0' 'tokenizers==0.23.3' ./provider/gateway/vllm_noise
bash provider/inference.sh serve
```

The example uses BF16, eager mode, a 1,024-token context, up to four simultaneous sequences and CPU offload on a 16 GiB card. Set OFFLOAD_GB=0 on a sufficiently large card. The extra CPU traffic can dominate latency. Record those settings in comparisons. To run the separate native control in a scheduled maintenance window, use the same script with baseline and the same flags. This omits the sampler. Never switch the live replica to baseline while taking traffic.

## Proof host

Prepare the committed R1 site, GPU prover, SP1 node, program keys and native verifiers as described in INTEGRATION.md. Set PROVER_BIN to the directory containing the proof tools if they are outside /usr/local/bin. Confirm access to the global locks, the correct state directory and the original checkpoint. The kit excludes these assets. The test site uses an experimental unkept key (a single-GPU key whose schedule is not verified by FL2's Lean 4 checker) with ECC disabled. Review both choices before deploying. Forward the authenticated inference service privately to 127.0.0.1:18911 on this host. In the extracted kit run the following with absolute paths.

```sh
umask 077
export FP_BASE=/srv/flashprove-serve LIVE=/private/service
export SYSTEM=/private/test-system.txt SERVE_PY=/private/proof-env/bin/python
python3.12 -m venv /private/proof-env
"$SERVE_PY" -m pip install dist/*.whl nvidia-ml-py
mkdir -m 700 -p "$LIVE"
# Provision $LIVE/vllm.token before continuing.
bash operator.sh pin
bash operator.sh start
```

Pin once per new site and signing identity. Save the final profile digest separately and check the trusted weight, safeguard and guest commitments before giving a customer access. Use start alone to resume with the same environment and state. The startup test requires a working FL2 sampler. Watch for 32 sampled tokens and a refused invalid temperature. FL2 and HiddenZK both take the shared RAM lock before the GPU lock. Each independent FL2 call consumes a finite commitment use even with an underfilled batch.

## Customer

Privately forward the provider gateway to 127.0.0.1:18913. Use the **customer** section of INTEGRATION.md with this port and the final digest of customer-profile.json. Use the numbered tokenizer, the public verifier kit and a separate gateway credential. Never share vllm.token, the generated provider configuration or the private directory with the customer. The local adapter holds its own API key. Keep end users away from the operator credentials and client administration routes.

In this profile a request has a 996-token total limit including private system and reasoning tokens. Use a different site for larger contexts. A receipt alone establishes what the provider signed. Check the final verdict and score of every selected proof. Save pending items, refusals and missing proofs alongside successes. The configured gateway retention is one day. Check retention and deletion on the proving host, backups and client separately.
