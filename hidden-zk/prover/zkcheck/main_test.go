package main

import (
	"testing"

	"github.com/consensys/gnark-crypto/ecc"
	"github.com/consensys/gnark/backend"
	"github.com/consensys/gnark/backend/plonk"
	bn254 "github.com/consensys/gnark/backend/plonk/bn254"
	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/frontend/cs/scs"
	"github.com/consensys/gnark/std/rangecheck"
	"github.com/consensys/gnark/test/unsafekzg"
)

// Like SP1's wrap circuit it has range checks, and with them one commitment of its own.
type small struct {
	X frontend.Variable
	Y frontend.Variable `gnark:",public"`
}

func (c *small) Define(api frontend.API) error {
	rangecheck.New(api).Check(c.X, 40)
	api.AssertIsEqual(api.Mul(c.X, c.X), c.Y)
	return nil
}

func TestCompare(t *testing.T) {
	circuit, err := frontend.Compile(ecc.BN254.ScalarField(), scs.NewBuilder, &small{})
	must(err)
	srs, lagrange, err := unsafekzg.NewSRS(circuit)
	must(err)
	proving, key, err := plonk.Setup(circuit, srs, lagrange)
	must(err)
	full, err := frontend.NewWitness(&small{X: 12345, Y: 12345 * 12345}, ecc.BN254.ScalarField())
	must(err)
	public, err := full.Public()
	must(err)
	for _, option := range []bool{true, false} {
		report, ok := compare(func() *bn254.Proof {
			var options []backend.ProverOption
			if option {
				options = append(options, backend.WithStatisticalZeroKnowledge())
			}
			proof, err := plonk.Prove(circuit, proving, full, options...)
			must(err)
			must(plonk.Verify(proof, key, public))
			return proof.(*bn254.Proof)
		}, circuit, proving.(*bn254.ProvingKey), key, full, public)
		if ok != option || report["commitment_count"] != 1 {
			t.Error(option, report)
		}
	}
}
