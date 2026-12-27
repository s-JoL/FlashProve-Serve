// zkcheck <plonk parameters> <witness.json>: does the prover's gnark glue really blind the quotient?
//
// It proves one witness twice with the same scripted randomness: with sp1.ProvePlonk, the code linked into the prover,
// and with plonk.Prove as SP1 calls it, without options. gnark's statistical option draws two more field elements b1, b2
// and changes nothing else before the last challenge. So L, R, O and Z must agree, and the shares of the quotient must
// differ by exactly b1·[X^(n+2)], b2·[X^(n+2)] - b1·[1] and -b2·[1]. The scripted randomness makes both proofs
// worthless as zero-knowledge proofs: use a public witness.
package main

import "C"

import (
	"bufio"
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"io"
	"math/big"
	"os"
	"sync"

	"github.com/consensys/gnark-crypto/ecc"
	curve "github.com/consensys/gnark-crypto/ecc/bn254"
	"github.com/consensys/gnark-crypto/ecc/bn254/fr"
	"github.com/consensys/gnark/backend/plonk"
	bn254 "github.com/consensys/gnark/backend/plonk/bn254"
	"github.com/consensys/gnark/backend/witness"
	"github.com/consensys/gnark/constraint"
	"github.com/consensys/gnark/frontend"
	"github.com/succinctlabs/sp1-recursion-gnark/sp1"
)

func must(err error) {
	if err != nil {
		panic(err)
	}
}

// script hands out sha256(0), sha256(1), … with the top bits cleared, so that every draw is one field element.
type script struct {
	sync.Mutex
	next, drawn int
}

func element(i int) (block [32]byte) {
	block = sha256.Sum256([]byte{byte(i), byte(i >> 8)})
	block[31] &= 0x0f
	return
}

func (s *script) Read(out []byte) (int, error) {
	s.Lock()
	defer s.Unlock()
	if len(out) != 32 {
		return io.ReadFull(system, out)
	}
	block := element(s.next)
	copy(out, block[:])
	s.next++
	s.drawn++
	return 32, nil
}

var system = rand.Reader

func scripted(first int, prove func()) int {
	s := &script{next: first}
	rand.Reader = s
	prove()
	rand.Reader = system
	return s.drawn
}

func load(path string, read func(io.Reader) (int64, error)) {
	file, err := os.Open(path)
	must(err)
	defer file.Close()
	_, err = read(bufio.NewReaderSize(file, 1<<20))
	must(err)
}

func times(point curve.G1Affine, scalar fr.Element, negative bool) (out curve.G1Affine) {
	out.ScalarMultiplication(&point, scalar.BigInt(new(big.Int)))
	if negative {
		out.Neg(&out)
	}
	return
}

func parse(proof io.Reader) *bn254.Proof {
	out := new(bn254.Proof)
	_, err := out.ReadFrom(proof)
	must(err)
	return out
}

// compare runs both provers. Each one also verifies its proof, for which gnark draws randomness too.
func compare(patchedProver func() *bn254.Proof, circuit constraint.ConstraintSystem, proving *bn254.ProvingKey,
	key plonk.VerifyingKey, full, public witness.Witness) (report map[string]any, ok bool) {
	var patched, stock *bn254.Proof
	drawnPatched := scripted(0, func() { patched = patchedProver() })
	drawnStock := scripted(2, func() {
		proof, err := plonk.Prove(circuit, proving, full)
		must(err)
		must(plonk.Verify(proof, key, public))
		stock = proof.(*bn254.Proof)
	})

	n := proving.Vk.Size
	one, top := proving.Kzg.G1[0], proving.Kzg.G1[n+2]
	var b1, b2 fr.Element
	for i, b := range []*fr.Element{&b1, &b2} {
		block := element(i)
		for j := range b { // the limbs as SetRandom fills them
			b[j] = binary.LittleEndian.Uint64(block[8*j:])
		}
	}
	plus, minus := times(top, b2, false), times(one, b1, true)
	var middle curve.G1Affine
	middle.Add(&plus, &minus)
	expected := [3]curve.G1Affine{times(top, b1, false), middle, times(one, b2, true)}
	blinded, equal := true, true
	for i := range expected {
		var difference curve.G1Affine
		difference.Sub(&patched.H[i], &stock.H[i])
		blinded = blinded && difference.Equal(&expected[i])
		equal = equal && patched.H[i].Equal(&stock.H[i])
	}
	same := patched.LRO == stock.LRO && patched.Z == stock.Z
	verified := plonk.Verify(patched, key, public) == nil
	return map[string]any{
		"domain_size":                              n,
		"commitment_count":                         len(stock.Bsb22Commitments),
		"random_field_elements_patched":            drawnPatched,
		"random_field_elements_stock":              drawnStock,
		"same_L_R_O_Z":                             same,
		"same_H":                                   equal,
		"H_differs_by_exactly_the_blinding_terms":  blinded,
		"patched_proof_verifies_with_official_key": verified,
		"stock_proof_verifies_with_the_same_key":   true,
	}, same && !equal && blinded && verified && drawnPatched == drawnStock+2
}

func main() {
	directory, witnessPath := os.Args[1], os.Args[2]
	circuit, proving, key := plonk.NewCS(ecc.BN254), new(bn254.ProvingKey), plonk.NewVerifyingKey(ecc.BN254)
	load(directory+"/plonk_circuit.bin", circuit.ReadFrom)
	load(directory+"/plonk_pk.bin", proving.UnsafeReadFrom)
	load(directory+"/plonk_vk.bin", key.ReadFrom)
	data, err := os.ReadFile(witnessPath)
	must(err)
	var input sp1.WitnessInput
	must(json.Unmarshal(data, &input))
	assignment := sp1.NewCircuit(input)
	full, err := frontend.NewWitness(&assignment, ecc.BN254.ScalarField())
	must(err)
	public, err := full.Public()
	must(err)

	report, ok := compare(func() *bn254.Proof {
		raw, err := hex.DecodeString(sp1.ProvePlonk(directory, witnessPath).RawProof)
		must(err)
		return parse(bytes.NewReader(raw))
	}, circuit, proving, key, full, public)
	out, err := json.MarshalIndent(report, "", "  ")
	must(err)
	os.Stdout.Write(append(out, '\n'))
	if !ok {
		os.Exit(1)
	}
}
