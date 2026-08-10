"""Elemental formulae derived from macromolecular composition, and the
aerobic elemental balance every heterotrophic reactor solves.

WHY THIS MODULE EXISTS. Rev E section 2.2 makes the methylotroph's lipid
fraction a *control parameter*, not a constant -- it is the design's primary
knob, swept over roughly 0.22-0.30. A fixed biomass formula cannot represent
that: lipid is more reduced and more carbon-dense than the protein and glucan
it displaces, so the reactor's oxygen demand, CO2 output and nitrogen draw all
move with it. This module derives the formula from the composition instead, so
one number changing moves the whole balance consistently.

WHY NOT CH1.8O0.5N0.2. The generic Roels (1983) formula that
`elemental_composition.yaml` still carries as `microbial_biomass_*` implies
11.39% nitrogen by mass -- roughly a 71%-protein biomass. Rev E's methylotroph
is 34% protein, and Rev E section 2.5's own fermenter nitrogen demand (0.39 kg
N/sol at 6.80 kg dry/sol, i.e. 5.7% N) agrees with the composition rather than
with the generic formula. Substituting the generic formula overstates the
fermenter's nitrogen draw by 99%, which would halve the apparent recovery of
the section 2.5 protein-recycle loop -- a number that would look entirely
plausible and be wrong. The generic formula remains correct for spirulina and
for cultured mammalian cells, which are the protein-dominated, low-lipid
biomasses it was derived for.

DERIVED FORMULA AT REV E'S DESIGN POINT (26% lipid / 34% protein / 30% glucan /
6% ash / 4% nucleic acid):

    CH(1.708)O(0.383)N(0.099)   gamma 4.645   43.89 C-mol/kg   52.7% C, 6.09% N

and the reaction, per sol, at 6.80 kg dry/sol fed by 15.72 kg methanol plus
1.14 kg of recycled protein hydrolysate (Rev E section 2.5):

    CH3OH + protein + O2 + NH3  ->  biomass + CO2 + H2O

Cross-check against Rev E section 2.4, whose figures were derived
independently by hand: O2 within 3%, CO2 within 3%, methanol within 0.1%. The
elemental balance and the degree-of-reduction balance agree with each other on
oxygen to four significant figures, which is the check that the two are
consistent rather than merely close -- see `test_methylotroph_scp.py`.

Every composition constant is sourced in `data/elemental_composition.yaml`
under the macromolecular component block.
"""

from __future__ import annotations

from dataclasses import dataclass

from marsbar_biosim.constants import constant

_ELEMENTAL = "elemental_composition.yaml"
_STOICHIOMETRY = "reactor_stoichiometry.yaml"

_CARBON_ATOMIC_MASS = 12.011
_HYDROGEN_ATOMIC_MASS = 1.008
_OXYGEN_ATOMIC_MASS = 15.999
_NITROGEN_ATOMIC_MASS = 14.007
"""IUPAC standard atomic weights, the same four `elemental_composition.yaml`
derives every molar mass in the project from. Kept as module constants rather
than YAML entries because they are the *basis* of that file rather than
entries in it -- every `..._molar_mass` source line states them explicitly.
"""

_COMPOSITION_SUM_TOLERANCE = 1e-9
"""Mass fractions must sum to 1 exactly, not approximately. This is a
construction check on a `MacromolecularComposition`, not a physical
measurement, so the tolerance is float noise rather than a modelling
allowance -- Rev E section 2.2's composition is defined so that
lipid + (0.60 - lipid) + 0.30 + 0.06 + 0.04 = 1.00 at every lipid fraction.
"""


@dataclass(frozen=True)
class ElementalFormula:
    """A dry biomass reduced to CH(a)O(b)N(c) per C-mol, plus what a mass
    balance needs to use it.

    `carbon_mol_per_kg` is per kg of *dry biomass including ash*, not per kg of
    the CHON portion. Ash carries no carbon, hydrogen, oxygen or nitrogen, so
    it appears in the mass balance and nowhere else; folding it into this
    property is what keeps callers from having to remember that.
    """

    hydrogen_per_carbon: float
    oxygen_per_carbon: float
    nitrogen_per_carbon: float
    carbon_mol_per_kg: float
    carbon_fraction: float
    nitrogen_fraction: float

    @property
    def degree_of_reduction(self) -> float:
        """Electrons available per C-mol, on the standard convention that
        takes CO2, H2O and NH3 as the zero references.

        gamma = 4 + H/C - 2(O/C) - 3(N/C).

        Used as an independent check on the elemental balance rather than as
        the balance itself: both must give the same oxygen demand, and if they
        disagree the composition and the reaction have drifted apart.
        """
        return (
            4.0
            + self.hydrogen_per_carbon
            - 2.0 * self.oxygen_per_carbon
            - 3.0 * self.nitrogen_per_carbon
        )

    @property
    def c_mol_mass(self) -> float:
        """Grams of CHON per C-mol. Excludes ash -- see `carbon_mol_per_kg`."""
        return (
            _CARBON_ATOMIC_MASS
            + self.hydrogen_per_carbon * _HYDROGEN_ATOMIC_MASS
            + self.oxygen_per_carbon * _OXYGEN_ATOMIC_MASS
            + self.nitrogen_per_carbon * _NITROGEN_ATOMIC_MASS
        )


@dataclass(frozen=True)
class MacromolecularComposition:
    """What a dry biomass is made of, by mass fraction.

    Rejects a composition that does not sum to 1. That is deliberate and it is
    the point of the type: the lipid fraction is swept, and a sweep that moved
    lipid without moving protein would silently create or destroy mass in
    every downstream balance rather than failing.
    """

    lipid: float
    protein: float
    glucan: float
    ash: float
    nucleic_acid: float

    def __post_init__(self) -> None:
        total = self.lipid + self.protein + self.glucan + self.ash + self.nucleic_acid
        if abs(total - 1.0) > _COMPOSITION_SUM_TOLERANCE:
            raise ValueError(
                f"biomass mass fractions must sum to 1.0, got {total!r} "
                f"(lipid={self.lipid}, protein={self.protein}, glucan={self.glucan}, "
                f"ash={self.ash}, nucleic_acid={self.nucleic_acid})"
            )
        for name, value in (
            ("lipid", self.lipid),
            ("protein", self.protein),
            ("glucan", self.glucan),
            ("ash", self.ash),
            ("nucleic_acid", self.nucleic_acid),
        ):
            if value < 0.0:
                raise ValueError(f"biomass {name} fraction cannot be negative, got {value!r}")

    def carbon_fraction(self) -> float:
        return (
            self.lipid * constant(_ELEMENTAL, "microbial_lipid_carbon_fraction")
            + self.protein * constant(_ELEMENTAL, "protein_carbon_fraction")
            + self.glucan * constant(_ELEMENTAL, "glucan_carbon_fraction")
            + self.nucleic_acid * constant(_ELEMENTAL, "nucleic_acid_carbon_fraction")
        )

    def hydrogen_fraction(self) -> float:
        return (
            self.lipid * constant(_ELEMENTAL, "microbial_lipid_hydrogen_fraction")
            + self.protein * constant(_ELEMENTAL, "protein_hydrogen_fraction")
            + self.glucan * constant(_ELEMENTAL, "glucan_hydrogen_fraction")
            + self.nucleic_acid * constant(_ELEMENTAL, "nucleic_acid_hydrogen_fraction")
        )

    def oxygen_fraction(self) -> float:
        return (
            self.lipid * constant(_ELEMENTAL, "microbial_lipid_oxygen_fraction")
            + self.protein * constant(_ELEMENTAL, "protein_oxygen_fraction")
            + self.glucan * constant(_ELEMENTAL, "glucan_oxygen_fraction")
            + self.nucleic_acid * constant(_ELEMENTAL, "nucleic_acid_oxygen_fraction")
        )

    def nitrogen_fraction(self) -> float:
        """Protein nitrogen plus nucleic-acid nitrogen.

        The nucleic-acid term is why this exceeds what protein content alone
        would give -- 6.09% against 5.44% at Rev E's design point -- and it is
        not negligible in the mineral ledger, where it is 10% of the
        fermenter's nitrogen demand.
        """
        return self.protein * constant(_ELEMENTAL, "protein_nitrogen_fraction") + (
            self.nucleic_acid * constant(_ELEMENTAL, "nucleic_acid_nitrogen_fraction")
        )

    def non_chon_fraction(self) -> float:
        """Mass fraction that the elemental balance cannot account for: ash,
        protein sulfur and nucleic-acid phosphorus.

        Small (7.7% at the design point) and load-bearing anyway. An aerobic
        balance on C, H, O and N closes those four elements and no others, so
        this mass has to enter the fermenter as dosed mineral salts or the
        *total mass* balance is short by 0.45 kg/sol -- 6.6% of the biomass --
        while every elemental balance still closes perfectly. Rev E section 2.4
        books it as "P/K/Mg/trace 0.33 kg" on the input side and as a media-prep
        and salt-dosing skid on the equipment side; Rev E section 7.3 is the
        loop that recovers most of it rather than shipping it.
        """
        return 1.0 - (
            self.carbon_fraction()
            + self.hydrogen_fraction()
            + self.oxygen_fraction()
            + self.nitrogen_fraction()
        )

    def formula(self) -> ElementalFormula:
        """Reduce this composition to a per-C-mol elemental formula."""
        carbon = self.carbon_fraction()
        carbon_mol_per_kg = carbon / _CARBON_ATOMIC_MASS * 1000.0
        carbon_mol_per_g = carbon / _CARBON_ATOMIC_MASS
        return ElementalFormula(
            hydrogen_per_carbon=(self.hydrogen_fraction() / _HYDROGEN_ATOMIC_MASS)
            / carbon_mol_per_g,
            oxygen_per_carbon=(self.oxygen_fraction() / _OXYGEN_ATOMIC_MASS) / carbon_mol_per_g,
            nitrogen_per_carbon=(self.nitrogen_fraction() / _NITROGEN_ATOMIC_MASS)
            / carbon_mol_per_g,
            carbon_mol_per_kg=carbon_mol_per_kg,
            carbon_fraction=carbon,
            nitrogen_fraction=self.nitrogen_fraction(),
        )


def methylotroph_composition(lipid_fraction: float | None = None) -> MacromolecularComposition:
    """Rev E section 2.2's composition at a given phase-II lipid fraction.

    Protein is `yeast_protein_plus_lipid_fraction - lipid_fraction`, not a
    constant: Rev E section 2.2 is explicit that "protein is neither targeted
    nor avoidable -- it is simply 0.60 - L of whatever biomass the sugar demand
    requires." Reading a separate `yeast_protein_fraction` constant here would
    let the two drift apart the moment the lipid fraction is swept.

    Glucan, ash and nucleic acid are invariant. Glucan being invariant is the
    load-bearing one: it is why biomass is pinned by the *sugar* demand rather
    than by fat or protein, and therefore why the yeast plant is sized the way
    Rev E sizes it.

    `lipid_fraction` defaults to the sourced design point (0.26). Callers
    sweeping it -- `control.py`'s band check, the lipid sweep in the tests --
    pass it explicitly.
    """
    lipid = (
        constant(_STOICHIOMETRY, "yeast_lipid_fraction")
        if lipid_fraction is None
        else lipid_fraction
    )
    protein = constant(_STOICHIOMETRY, "yeast_protein_plus_lipid_fraction") - lipid
    if protein < 0.0:
        raise ValueError(
            f"lipid fraction {lipid!r} exceeds yeast_protein_plus_lipid_fraction "
            f"({constant(_STOICHIOMETRY, 'yeast_protein_plus_lipid_fraction')!r}), which would "
            "require negative protein -- Rev E section 2.2's composition model does not extend "
            "there, and the lipid band is 0.22-0.30"
        )
    return MacromolecularComposition(
        lipid=lipid,
        protein=protein,
        glucan=constant(_STOICHIOMETRY, "yeast_glucan_fraction"),
        ash=constant(_STOICHIOMETRY, "yeast_ash_fraction"),
        nucleic_acid=constant(_STOICHIOMETRY, "yeast_nucleic_acid_fraction"),
    )


@dataclass(frozen=True)
class ElementalAmounts:
    """Moles of each element in one stream. The currency `solve_aerobic_balance`
    works in, so that a substrate can be a sugar, a protein or an alcohol
    without the solver knowing which."""

    carbon_mol: float = 0.0
    hydrogen_mol: float = 0.0
    oxygen_mol: float = 0.0
    nitrogen_mol: float = 0.0

    def __add__(self, other: ElementalAmounts) -> ElementalAmounts:
        return ElementalAmounts(
            carbon_mol=self.carbon_mol + other.carbon_mol,
            hydrogen_mol=self.hydrogen_mol + other.hydrogen_mol,
            oxygen_mol=self.oxygen_mol + other.oxygen_mol,
            nitrogen_mol=self.nitrogen_mol + other.nitrogen_mol,
        )

    def scaled(self, factor: float) -> ElementalAmounts:
        return ElementalAmounts(
            carbon_mol=self.carbon_mol * factor,
            hydrogen_mol=self.hydrogen_mol * factor,
            oxygen_mol=self.oxygen_mol * factor,
            nitrogen_mol=self.nitrogen_mol * factor,
        )


def amounts_from_formula(formula: ElementalFormula, dry_mass_kg: float) -> ElementalAmounts:
    """Element moles in `dry_mass_kg` of a biomass with this formula."""
    carbon_mol = formula.carbon_mol_per_kg * dry_mass_kg
    return ElementalAmounts(
        carbon_mol=carbon_mol,
        hydrogen_mol=carbon_mol * formula.hydrogen_per_carbon,
        oxygen_mol=carbon_mol * formula.oxygen_per_carbon,
        nitrogen_mol=carbon_mol * formula.nitrogen_per_carbon,
    )


@dataclass(frozen=True)
class AerobicBalance:
    """The four unknowns of an aerobic growth reaction, in moles.

    `ammonia_mol` is signed. Positive means the reaction needs reduced nitrogen
    from outside (the methylotroph case -- biomass is more nitrogen-rich than
    its substrates). Negative means the substrates carry more nitrogen than the
    biomass retains and the surplus leaves the reactor (the cultured-meat case,
    where amino acids are fed well above what the cells build into protein --
    real mammalian culture excretes it as ammonia).

    Keeping one signed field rather than two is what makes it impossible to
    account for a nitrogen surplus and a nitrogen demand at the same time.
    """

    oxygen_mol: float
    carbon_dioxide_mol: float
    water_mol: float
    ammonia_mol: float


def solve_aerobic_balance(
    substrates: ElementalAmounts, biomass: ElementalAmounts
) -> AerobicBalance:
    """Close `substrates + O2 + NH3 -> biomass + CO2 + H2O` on C, H, O and N.

    Four equations, four unknowns, solved in the only order that does not
    require iteration:

        CO2  = C_in - C_biomass
        NH3  = N_biomass - N_in                    (signed -- see `AerobicBalance`)
        H2O  = (H_in + 3*NH3 - H_biomass) / 2
        O2   = (O_biomass + 2*CO2 + H2O - O_in) / 2

    No slack term anywhere, per build spec standard 4 and Rev E's own
    discipline: if the composition and the substrate are inconsistent this
    returns a negative oxygen or CO2 demand and the caller raises, rather than
    a residual being quietly absorbed.

    The oxygen figure this returns is checked against the independent
    degree-of-reduction balance in the tests. They agree to four significant
    figures at the design point, which is what establishes that the derived
    composition and this reaction describe the same organism.
    """
    carbon_dioxide_mol = substrates.carbon_mol - biomass.carbon_mol
    ammonia_mol = biomass.nitrogen_mol - substrates.nitrogen_mol
    water_mol = (substrates.hydrogen_mol + 3.0 * ammonia_mol - biomass.hydrogen_mol) / 2.0
    oxygen_mol = (
        biomass.oxygen_mol + 2.0 * carbon_dioxide_mol + water_mol - substrates.oxygen_mol
    ) / 2.0
    return AerobicBalance(
        oxygen_mol=oxygen_mol,
        carbon_dioxide_mol=carbon_dioxide_mol,
        water_mol=water_mol,
        ammonia_mol=ammonia_mol,
    )


def oxygen_from_degree_of_reduction(
    substrate_electrons: float, biomass_electrons: float, ammonia_mol: float
) -> float:
    """Oxygen demand (mol) from the electron balance, as a cross-check on
    `solve_aerobic_balance`.

    Electrons in must equal electrons out, with O2 at -4 per mol. Nitrogen
    supplied as NH3 is at the zero reference and contributes nothing; a
    *surplus* released as NH3 (negative `ammonia_mol`) likewise contributes
    nothing, which is why this function only needs the term to assert that the
    caller is on the ammonia convention rather than an N2 one.

        O2 = (substrate_electrons - biomass_electrons) / 4
    """
    del ammonia_mol  # zero-reference on the NH3 convention; see docstring
    return (substrate_electrons - biomass_electrons) / 4.0
