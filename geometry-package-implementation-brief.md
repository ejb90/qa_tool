# Python geometry package: implementation brief

## 1. Purpose and agreed direction

Implement a scriptable, reproducible geometry overlay for defining geometry that feeds CAD and meshing tools. Support 1D, 2D and 3D construction, composition, metadata on primitives and compound objects, reusable body definitions, nested assemblies and backend adapters.

The public API should look like ordinary geometry code: `Line`, `Circle`, `Sheet`, `Sphere`, etc. Users should not have to write `Entity(...)` or implement a wrapper class for each object. Internally, use a shared representation and generated constructors where appropriate.

Use existing geometry engines for geometric computation. Start with build123d/OpenCASCADE and a Gmsh meshing route. Keep the model definition independent of native handles. Investigate COMPAS before duplicating its backend abstraction, but do not assume its evaluated BRep abstraction preserves the intended construction recipe.

This is an implementation specification, not an existing implementation. Examples importing `geometry` describe the proposed package. Native build123d examples are labelled explicitly. Package name is provisional. Do not add this unrelated package to the current qa_tool application merely because that repository is open.

## 2. Native capabilities versus proposed features

| Feature | Existing build123d | Proposed overlay responsibility |
|---|---|---|
| Primitives and CAD operations | Python construction on OpenCASCADE | Portable recipes and consistent semantics |
| `BuildLine` | Builder collecting curve geometry | Optional authoring convenience; not a wire itself |
| Closed planar region | `make_face` returns a Sketch containing a face | `Sheet` constructor with explicit boundaries and validation |
| Nested geometry | `Compound(children=...)`, labels and locations | Persistent assembly definitions and instance references |
| Placement | `Pos`, rotations, locations | Unit-aware transforms and explicit occurrence identity |
| Basic attributes | Labels, colours, material integration | Arbitrary structured metadata and references |
| Units | Numeric constants such as MM, CM, IN | Pint quantities, dimensional validation and custom units |
| Materials | Integration with separate bd_materials package | Unit-aware properties, provenance and backend/solver mapping |
| Parametric reuse | Python scripts rebuild shapes | Serializable dependencies and reference semantics |

Backend dependency names and version bounds must be verified against the selected release. build123d uses compiled OCCT Python bindings; supported binary wheels normally avoid a separate CAD application or local kernel build. Pin the complete resolved dependency set, not just build123d.

## 3. Example target API

```python
from geometry import (
    Line, ThreePointArc, Circle, Sheet, Sphere,
    Assembly, Extrude, Section, Plane, units as u,
)

bottom = Line((0, 0), (40, 0), units=u.mm,
              id="panel.bottom", metadata={"boundary": "wall"})
right = Line((40, 0), (40, 20), units=u.mm, id="panel.right")
top = ThreePointArc((40, 20), (20, 30), (0, 20),
                    units=u.mm, id="panel.top")
left = Line((0, 20), (0, 0), units=u.mm, id="panel.left")
hole = Circle(radius=4 * u.mm, id="panel.hole")

profile = Sheet(
    boundary=[bottom, right, top, left],
    holes=[hole],
    id="panel.profile",
    metadata={"references": ["drawing:A"]},
)
panel = Extrude(profile, distance=5 * u.mm, id="panel")

ball = Sphere(radius=1 * u.cm, id="ball",
              metadata={"material_id": "steel"})
ball2 = ball.instance(id="ball2", position=(3 * u.cm, 0, 0))
ball3 = ball.instance(id="ball3", position=(0, 2 * u.inch, 0))

subassembly = Assembly(id="group", children=[ball, ball2, ball3])
model = Assembly(id="model", children=[panel, subassembly])
```

All of the above is proposed API. Explicit operation constructors come first. Arithmetic such as `outer - inner` can later create equivalent operation nodes, but must have an explicit policy for result IDs and metadata. Avoid silently choosing a material for a union of different materials.

## 4. Core architecture and data model

Separate these concerns:

1. Authoring API: constructors, parameters, operations and instance conveniences.
2. Intermediate representation (IR): immutable/versioned definitions and operation graph.
3. Semantic model: metadata, material assignments, named regions and boundaries.
4. Evaluation: backend capabilities, numerical policy, native geometry and lineage mappings.
5. Assembly traversal: occurrence identity and local/world placement.
6. Mesh preparation and meshing: partitions, interfaces, size fields and labels.
7. Persistence, viewing, export, diagnostics and command line.

Suggested internal records:

| Record | Essential fields |
|---|---|
| Geometry/operation definition | Stable ID, operation type/version, typed parameters, input references, metadata |
| Assembly definition | Stable ID, ordered child occurrences, metadata |
| Instance/occurrence | Stable ID, definition reference, relative transform, overrides |
| Material definition | ID, physical properties/models, provenance, optional appearance |
| Semantic selection | ID, source/operation reference, selector expression, cardinality expectations |
| Evaluated result | Native handles, topology mapping, diagnostics, build provenance |
| Mesh specification | Region/interface references, sizing and meshing settings |

Use one generic definition representation, with schemas per operation; no wrapper subclass per primitive. Typed facade functions may be handwritten or generated. Preserve useful constructor signatures and IDE completion instead of exposing only `*args, **kwargs`.

Backend-native objects stay inside evaluated results/adapters. Avoid using Python object identity or native shape hashes as persistent IDs. Keep definition IDs distinct from content hashes and occurrence IDs. Assembly names/paths are useful selectors but can change when hierarchy is edited.

## 5. Units and parameters: foundational requirement

Use Pint with an explicit shared project registry. Support arbitrary compatible units and project-defined custom units.

```python
metric = Line((0, 0), (10, 0), units=u.cm)
imperial = Line((0, 0), (4, 0), units=u.inch)
mixed = Line((0, 0), (2 * u.inch, 30 * u.mm))

u.define("module_pitch = 12.5 * millimeter")
custom = Line((0, 0), (8 * u.module_pitch, 0))
```

Rules:

- Explicit quantities retain their units; `units=` interprets bare length values only.
- Bare zero may be accepted in dimensional slots as a documented convenience. Other bare dimensional numbers need an explicit constructor/default context.
- Resolve default units when constructing a node. Later evaluation must not depend on ambient mutable defaults.
- Validate lengths, areas, volumes, angles, dimensionless factors, translations, mesh sizes, tolerances and physical material properties by parameter schema.
- Angles need semantic validation beyond generic dimensional checks because they may be dimensionless in Pint. Define radians/degrees policies explicitly.
- Keep one registry per model/project; detect incompatible registries and provide deliberate conversion/import rules.
- Preserve authored magnitude/unit information where useful. Normalize recipe lengths to metres and angles to radians for evaluation and comparison.
- Use a fixed backend scale: convert to millimetre numeric values for build123d, then restore quantity-bearing measurements. Scale area and volume by the appropriate powers.
- Geometry measurement results return quantities; `.length.to(u.inch)` should be natural.
- Save custom unit definitions and their version/hash before serializing quantities that use them. Prevent silent redefinition after use.
- Store both the authored representation and normalized meaning without treating floating-point results as exact. Define numeric encoding and hashing policy.
- Read import units or require an explicit assumption. Exports and meshes must declare/document their scale; prevent conversion twice.
- Display unit changes must not modify geometry.

Native build123d example, without the overlay:

```python
from build123d import Line, CM, IN
a = Line((0, 0), (10 * CM, 0))
b = Line((0, 0), (4 * IN, 0))
```

CM and IN are numeric conversion factors (10 and 25.4 relative to MM), not retained physical quantities. Native geometry does not remember the authored units or perform Pint-style dimensional checking.

Distinguish a custom unit from a design parameter. If changing pitch should rebuild the model, use a named parameter with a dependency expression, rather than redefining a unit. Expressions should use a controlled serializable AST, not arbitrary executable code.

## 6. Geometry types, coordinates and symmetry

Distinguish intrinsic/topological dimension from embedding dimension. An edge can be embedded in XYZ; a planar face in XYZ is still two-dimensional.

Support authoring in x, xy, xyz, r-theta, rz, r-theta-z and r-theta-phi. Define frames, origins, axes, handedness, angular units/ranges and spherical convention. Suggested spherical convention: theta is azimuth around Z; phi is polar angle from +Z.

Coordinate conversion of points is not equivalent to transforming a curve definition. A straight segment between converted polar points is not a constant-radius arc. Define primitive/path semantics, orientation transformations, periodic seams, poles and r=0 behaviour explicitly. Do not approximate analytic geometry by sampling unless the user requests an approximation with an error bound.

Keep geometry coordinates separate from analysis interpretation. An rz profile can mean an ordinary planar region or an axisymmetric model. Axisymmetric volume weights and spherical metrics belong to the analysis/solver interpretation, not a display-plane transform.

Implement Section, Projection, symmetry reduction, Extrude and Revolve as distinct operations. A planar slice is an intersection; a projection is a footprint. Store the cutting plane and allow conversion into its local XY frame. A section cannot reconstruct arbitrary 3D geometry; revolving is appropriate for rotationally symmetric construction.

## 7. From lines to faces and solids

Terminology:

- Edge: a bounded curve.
- Wire: connected edges, open or closed.
- Face: a bounded surface region, optionally with inner boundaries; zero thickness.
- Sketch: build123d container for planar faces.
- Shell: connected surface faces.
- Solid: closed volumetric region.
- Compound/assembly: grouping, not necessarily connected or fused.

Native build123d `BuildLine` is a builder, not a wire. Its `.line` is collected curve geometry, and `.edges()`/`.wires()` expose edges/connected chains. Collection alone does not guarantee closure or connectivity.

```python
# Native build123d example
from build123d import BuildLine, Line, ThreePointArc, make_face, extrude

with BuildLine() as outline:
    Line((0, 0), (40, 0))
    Line((40, 0), (40, 20))
    ThreePointArc((40, 20), (20, 30), (0, 20))
    Line((0, 20), (0, 0))

profile = make_face(outline.edges())
solid = extrude(profile, amount=5)
```

Overlay `Sheet` initially means a planar region, with explicit outer boundary and holes. Validate closure, coplanarity, endpoint tolerance, self-intersections, duplicate edges and branches. Reuse endpoint definitions to reduce accidental gaps. An arbitrary crossing-line network needs explicit region extraction, not automatic guessing.

Creating a face must preserve source-edge records and establish a correspondence to resulting boundaries. Merely listing source IDs is construction provenance, not a reliable subshape mapping.

## 8. Initial CAD scope

Expose a declared subset first:

- Primitives: lines/polylines, circular arcs, circles/ellipses, polygons/rectangles, boxes, cylinders, cones/frustums, spheres and tori.
- Extend later to splines, Bezier/B-spline definitions, helices and specialized profiles, where adapter coverage is established.
- Transform: translation, rotation, reflection and scaling with explicit frames.
- Boolean: union, difference and intersection.
- Construction: make face, extrude, revolve, sweep and loft.
- Modification/query: section, split, trim, offset, thicken, fillet and chamfer, staged by need and capability.

For concentric spheres, distinguish nested overlapping balls from non-overlapping core/shell regions. A central section of shells gives annular regions; an off-centre section may change topology or be empty. Revolve a half-profile that stays on one side of the axis rather than a full disc crossing it.

Trim must specify cutter extent (finite or extended), selected intersection, retained side/point, endpoint behaviour and tolerance. Define zero/multiple intersections, coincidence and skew 3D cases. Subtracting a crossing line does not select a retained segment.

Adapters declare operation support, dimensional restrictions and approximation capabilities. Unsupported features must produce clear errors, never silent fallback. Distinguish invalid input, unsupported capability and kernel failure. Healing/snap policies must be configured and recorded.

## 9. Metadata, selection and topology evolution

Allow namespaced JSON-compatible metadata on primitives, operations, regions, boundaries, assemblies and occurrences. Core fields should have schemas; extensions remain possible. References should be IDs/URIs, not Python pointers.

Keep the overlay record authoritative. Mirror labels, colours and supported materials into evaluated shapes for native visualization/export. Do not rely on arbitrary Python attributes surviving CAD operations or exchange formats.

Separate:

1. Source provenance: which definitions/operations produced this object.
2. Semantic identity: what region/boundary means to users and solvers.
3. Topology correspondence: which evaluated edges/faces carry that meaning now.

Track generated, modified, deleted, split and merged topology where supported. Use operation history plus validated geometric/adjacency selectors. Native entity numbers and enumeration order are not stable semantic identifiers. Ambiguous or missing mappings must fail visibly instead of misassigning boundary conditions.

Specify inheritance/conflict policies per operation. An edge split may transfer its boundary tag to all descendants; a union of material-conflicting bodies needs explicit resolution or partitioning. Face disappearance or feature merging must invalidate or re-resolve selections.

Keep geometry and semantic caches separate so metadata edits do not unnecessarily recompute CAD geometry.

## 10. Materials and bd_materials integration

build123d already has native material integration through the separate `bd_materials` package. It provides a curated catalogue, custom material constructors, physical properties (often typical ranges), surface finishes and rendering appearance. It is not a general solver constitutive/EOS system and is not based on Pint quantities.

```python
# Native build123d/bd_materials example
from build123d import Sphere
from bd_materials import metals, finishes

ball = Sphere(10)
ball.material = metals.aluminum(finish=finishes.brushed())
density = ball.material.material.density  # kg/m³ convention
mass = ball.mass()                       # grams by default
```

Reuse catalogue data through an adapter instead of requiring a new catalogue from scratch. Map predefined property units to Pint quantities. Preserve exact grade identity, source package/version and any overrides. Avoid depending on a catalogue's changing family default.

Separate physical properties, material provenance, body/region assignment, appearance/finish and analysis-specific material models. Density, modulus and conductivity must carry validated units. Preserve ranges and missing/not-applicable states; do not silently choose midpoints or treat typical values as validated simulation inputs.

Support custom project materials, references, tabulated temperature-dependent properties and later explicit serializable constitutive/EOS models. A body references a material ID; an occurrence may override the assignment without copying geometry. Assembly materials are optional defaults and do not overwrite explicit child assignments.

Keep different material volumes as separate regions until explicit meshing preparation establishes interfaces. Assigning one material to a fused body does not preserve former internal regions.

## 11. Reuse, instances and assembly hierarchy

Define a body once and create occurrences referencing it:

```python
# Proposed overlay API
ball = Sphere(radius=10 * u.mm, id="ball")
ball2 = ball.instance(id="ball2", position=(30 * u.mm, 0, 0))
balls = Assembly(id="balls", children=[ball, ball2])
balls2 = balls.instance(id="balls2", position=(0, 50 * u.mm, 0))
model = Assembly(id="model", children=[balls, balls2])
```

`ball2 = ball` is only a Python alias, not another occurrence. `.instance()` and explicit `Instance(...)` are overlay APIs. Native build123d placement uses expressions such as `Pos(30, 0, 0) * ball`; those evaluated shapes alone do not preserve the overlay's parametric reference relationship.

Definitions store geometry or child occurrences. Instances store definition references, stable occurrence IDs, parent-relative placement and metadata/material overrides. Automatically create identity-placement occurrences for direct definitions in children lists. Instance-of-instance behaviour must be explicit: either reference the underlying definition with composed placement or reject ambiguity.

Traverse local transforms to compute world placement. Prevent cycles and allow shared definitions. Keep definitions immutable/versioned; a new revision should rebuild dependent occurrences under an explicit update policy, not through uncontrolled mutable aliasing. A shape modification affecting only one occurrence creates a variant definition rather than changing all instances.

Occurrence paths such as `group_b/ball2` are useful for navigation, but persistent occurrence identity should survive renaming/reparenting. Transform order and rotation conventions need documented tests.

An assembly groups objects; it does not fuse, partition or guarantee contact. Provide explicit Fuse and Partition/Imprint operations. Preserve hierarchy even if an exporter or mesher flattens it. Map results back to definition and occurrence IDs.

## 12. Meshing and exchange

Keep meshing controls separate from geometry: global/local size, region constraints, distance fields, conformal/nonconformal interfaces and later periodicity, boundary layers and structured constraints.

For Gmsh: evaluate/import geometry, partition/imprint when requested, resolve semantic region/boundary mapping after topology changes, then create physical groups and mesh. Return a mesh artifact plus mappings from semantic IDs/occurrences to cells and boundary entities.

CAD compounds containing touching solids are not sufficient to guarantee a conformal mesh. Coincident faces, shared topology and matching mesh nodes are distinct requirements.

Use format adapters, possibly meshio, only after verifying required labels and element data survive. CAD exports should have versioned metadata/recipe sidecars where native formats cannot preserve the full model. Imported geometry may be a checksummed external asset; do not claim to recover its original recipe.

## 13. Viewing and diagnostics

Start with evaluated build123d geometry displayed through OCP viewer integration, such as ocp_vscode. Support hierarchy, labels, colours, transparency, per-occurrence visibility, sections and selecting semantic IDs.

Avoid representing viewer output as authoritative geometry. The viewer may tessellate exact CAD shapes. Diagnostics should identify source operation, definition/occurrence, failed selection and numerical policy. Provide headless build and validation paths for batch/HPC execution.

## 14. Serialization, reproducibility and caching

Version the IR and implement migrations. Serialize typed parameters, expressions, references, registry definitions, frames, selections, materials and assembly occurrences. Do not require pickle or arbitrary Python execution to load a saved declarative model. Python authoring scripts may remain ordinary executable programs, but the evaluated recipe snapshot is data.

Record package, Python, bindings, kernel and mesher versions; imported-asset hashes; units/backend scale; tolerances; meshing settings; seeds; repairs; and relevant execution settings. Pin dependencies with a lockfile for each supported environment.

Separate hashes for normalized geometric semantics, metadata/analysis assignments and authored presentation. Define canonical ordering, numeric representation and handling of equivalent quantities. Do not quantize away meaningful small features simply to improve hash matches.

Distinguish reproducibility of recipes, geometric equivalence within tolerance and byte-identical artifacts. Do not promise identical face numbering or mesh bytes across kernels/platforms. Cache native results only with backend/version/policy keys; persist recipe and semantic identity independently.

## 15. Suggested package layout

```text
src/<package>/
    api/            # Typed public constructors and operations
    model/          # Definitions, instances, assemblies and references
    parameters/     # Pint registry, dimensions and expression AST
    coordinates/    # Frames, charts and symmetry interpretation
    metadata/       # Schemas, inheritance and provenance
    materials/      # Project definitions and bd_materials adapter
    topology/       # Semantic selectors and lineage mappings
    backends/       # Protocols and build123d evaluator
    meshing/        # Mesh specifications and Gmsh adapter
    persistence/    # Serialization, migrations, hashes and manifests
    visualization/ # Viewer bridge
    cli/            # Validate, build, inspect and export
tests/
examples/
docs/
```

Keep core installation usable without CAD/viewer dependencies. Provide optional extras for build123d, Gmsh and viewing. Publish capability coverage and compatible dependency versions rather than claiming universal backend support.

## 16. Delivery stages and acceptance criteria

| Stage | Deliverable | Exit criteria |
|---|---|---|
| 1 | API contracts and fixtures | Proposed/native APIs separated; units, IDs and operation policies documented |
| 2 | Core IR, units and metadata | Schema round trips; custom-unit reload; mixed-unit and dimensional validation |
| 3 | Primitives, boundaries and faces | Line/arc profile with hole has expected area and validated boundary mapping |
| 4 | CAD operations and lineage | Cuts, trims, extrusion, revolve and section preserve intended semantic regions |
| 5 | Assembly definitions and instances | Nested transforms, reuse, overrides, variants and cycle rejection pass |
| 6 | Viewing and exchange | Hierarchy inspectable; CAD plus manifest export works with supported metadata |
| 7 | Gmsh preparation and meshing | Labelled multi-material 2D and extruded 3D examples preserve regions/interfaces |
| 8 | Second backend subset | Geometric/semantic invariants agree; genuinely distinct kernel assessed before independence claims |

Implement one complete vertical path before broadening the primitive catalogue. Do not defer units, occurrence identity or boundary mapping until after all CAD operations are exposed.

## 17. Required demonstrators and tests

1. Mixed-unit closed line/arc profile, inner hole, face, extrusion and planar section.
2. Concentric sphere definition list, non-overlapping core/shell regions, centre/off-centre sections and a valid revolved half-profile.
3. One sphere reused at multiple translations, then repeated within nested assemblies with occurrence-specific metadata/materials.
4. Multi-material domain with named external boundaries and conformal internal interfaces, meshed in 2D and 3D.
5. Custom Pint unit and named design parameter, saved and reloaded without external mutable defaults.

Validate lengths/areas/volumes, containment, connectivity, holes, region coverage, interface adjacency, occurrence transforms and required labels. Test gaps, branches, self-intersections, tangencies, absent/multiple intersections, disappearing features, ambiguous selectors and empty sections. Check quantity dimensions and transformed vector/orientation semantics.

Compare backends using geometric and semantic invariants, not face order or tessellation bytes. Use focused integration tests against real kernels/meshers as well as core schema tests. A screenshot is not sufficient evidence of correct topology or metadata propagation.

## 18. Deferred scope and remaining decisions

Defer full sketch constraint solving, arbitrary non-planar surface reconstruction, unrestricted callable property models, automatic region inference from arbitrary line networks, universal backend parity and specialized meshing algorithms.

Choose a package name, supported Python/platform versions, first solver/export targets, and initial numerical tolerances during implementation. Do not invent a universal tolerance; relate supported scale ranges to the selected kernel and record the policy.

## Primary project documentation

- build123d: https://build123d.readthedocs.io/en/stable/
- Objects: https://build123d.readthedocs.io/en/stable/objects.html
- Operations: https://build123d.readthedocs.io/en/stable/operations.html
- Native unit factors: https://build123d.readthedocs.io/en/stable/build_part.html
- bd_materials: https://github.com/bernhard-42/bd_materials
- Pint: https://pint.readthedocs.io/en/stable/
- COMPAS: https://compas.dev/
- Gmsh: https://gmsh.info/doc/texinfo/gmsh.html
- CadQuery/OCCT bindings: https://github.com/CadQuery/OCP

Check exact APIs and compatibility against pinned releases before coding; documentation on development branches may differ.
