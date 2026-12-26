# Other languages

<!-- atlasx: describes
  src/atlasx/scanner.py src/atlasx/dart.py src/atlasx/rust.py src/atlasx/kotlin.py
  src/atlasx/go.py
-->

A draft. Besides Python, JavaScript and TypeScript, whose rules are in
[the atlas](03_the_atlas.md) and in [How it works](../00_overview/01_how_it_works.md), atlasx reads
these languages, in the atlas and with `atlasx check --since`:

| Language | Files |
|---|---|
| [Dart](#dart) | `.dart` |
| [Rust](#rust) | `.rs` |
| [Kotlin](#kotlin) | `.kt`, `.kts` |
| [Go](#go) | `.go` |

## What they share

Each is read with a scanner that is part of atlasx. It tells code from text and comments, pairs
every bracket, and reads the declarations from what is left. A file whose quotes or brackets do not
come out even, or that holds a declaration the scanner does not know, is not read, and each answer
of the atlas names such files. A file that a program wrote is left out.

- **A name is reported only when its word is nowhere in the repository any more**, except in
  Markdown files and in the comments of its own language. For what belongs to a class, such as
  `Ledger.post`, the name went when either word did: another class may well have a `post`.
- **A name may be made by something a scanner cannot see.** When a mark or a macro from which code
  is made is new since the base, a name that holds the name of what it is given is not reported; nor
  is any name when a file newly gives on all of a package.
- **A doc may write other signs than a dot**: `Ledger.post`, `Ledger::post` and `Ledger#post` name
  the same method.
- **A file depends on a name when it can see it and reads it.** A name that a function declares for
  itself, such as a parameter, is not taken for the one that an import gives.
- **What depends on a file** is every file that imports it, and every file that takes one of its
  names from another, such as the one file by which a package is imported.
- **`main`** is where a program starts, so two files that define it are not given as a name defined
  twice.
- **A method or a field has the dependents that name its class too.** A file that calls `post` on
  something, and never writes `Ledger`, is not seen.

## Dart

- **Definitions**: classes, mixins, enums, extensions, extension types and typedefs; functions,
  getters, setters, constants and variables at the top of a file; and methods, fields, accessors
  and named constructors as `Ledger.post`. An operator and what an extension without a name adds
  are left out, as no doc can name them.
- **Imports**: a relative path, and `package:shop/cart.dart` where a `pubspec.yaml` in the
  repository says `name: shop`. When two folders have the same name, only their own files reach
  them by it. `export`, `show`, `hide`, `as` and imports under a condition are followed. A file and
  its parts, by `part` and `part of`, are one library: each sees the others' names, and what the
  library imports.
- **An extension** is used where a file imports it and reads something it adds.
- **Tests**: files whose name ends with `_test.dart`, and those in a `test` or `integration_test`
  folder. The count is of calls of `test` and `testWidgets`; a `group` holds tests and is not one.
- **Left out**: files named `*.g.dart`, `*.freezed.dart` and the like, and those whose first
  comment says that a program wrote them.

## Rust

- **Definitions**: functions, structs, enums, unions, traits, type aliases, constants, statics and
  macros, a macro with its sign, as `refund!`; fields and variants; and what an `impl` or a trait
  holds, by its type, as `Ledger::post`. What is in a module written inside the file is named after
  the module, as `imp::open`. What is implemented for every type, or for one without a name such as
  a slice, is left out.
- **Macros**: what a macro makes is not seen. What it is given in braces is read when it is plain
  declarations, as in `cfg_unix! { fn open() {} }`, and says nothing when it is not.
- **Imports**: `mod x;`, with `#[path = "..."]`; `use`, with `crate`, `self`, `super`, lists, `as`
  and `*`; `pub use`, which gives a name on; `extern crate`; and paths written where they are used,
  as `crate::money::refund()`, also in a mark's text, as `#[serde(with = "crate::dates")]`. A file
  that no `mod` names, as a macro may have written it, has the place that its path says.
- **Crates**: another crate of the repository is reached where the `Cargo.toml` of the importing one
  gives its `path`, or says `workspace = true` and the workspace gives it, or the workspace has it
  under `[patch.crates-io]`. The programs and tests of a crate know its library by its name. A crate
  asked for by version alone is not followed.
- **A macro without a path** is that of its own crate, when one file alone defines it, or of a crate
  taken with `#[macro_use] extern crate`.
- **Tests**: files under a `tests` folder, and those named `tests.rs`, `test_*.rs` or `*_test.rs`;
  and the code marked `#[test]` or `#[cfg(test)]` inside any other. A name that only such code uses
  is used by a test, and its row says so. The count is of marks whose last word is `test`, as in
  `#[tokio::test]`, and the like, such as `#[rstest]`.
- **Left out**: files whose first comment says that a program wrote them.

## Kotlin

- **Definitions**: classes, interfaces, objects, enums with their entries, type aliases, functions
  and properties; and their members by the class, as `Ledger.post`, with what the first constructor
  takes as `val` or `var`. What a companion object holds is the class's own, as `Ledger.of`. A name
  written in words, as a test's often is, is left out. A `.kts` script is read for what it declares.
- **An extension** is found by its own name, `total`, and by what it extends, as `List.total`.
- **Imports**: by package and name, with `as` and `*`; and a name written with its package where it
  is used. A package is what the files say, whatever folder they are in.
- **Files of one package** see each other without an import, so one that reads a name of another
  depends on it, and its row says "without an import". A name that the file has from elsewhere comes
  first: from an import, from its own class, or from a class it extends whose code is here.
- **Projects**: a folder with a `build.gradle`, `build.gradle.kts` or `pom.xml` is one. When two
  projects define the same name in the same package, a file takes that of its own, and one in a
  third project takes neither. What is `internal` is seen in another project only by an import that
  names it. The parts of one project for each platform, `expect` and `actual`, are taken together.
- **An extension after a dot**, as in `orders.total()`, counts when an import names it. Without one
  it counts only when no class here has a member of that name, and the name is not a common one such
  as `map` or `close`.
- **Tests**: files under a `test` or `tests` folder, or one such as `commonTest`, and those named
  `*Test.kt`, `*Tests.kt` or `*Spec.kt`. The count is of functions marked `@Test`,
  `@ParameterizedTest`, `@RepeatedTest`, `@TestFactory` and the like.
- **Left out**: files whose first comment says that a program wrote them. Java files are not read.

## Go

- **Definitions**: functions, structs, interfaces and other types, constants and variables at the
  top of a file; methods, fields and the methods of an interface by the type, as `Ledger.Post`. A
  type that a struct holds without a name is a field too. `init` and `_` are left out, as nothing
  can call them. A doc may also write `(*Ledger).Post`.
- **Packages**: the files of one folder that say the same `package` see each other's names, so one
  that uses a name of another depends on it, and its row says "without an import". What a test file
  defines is seen by the tests of its own folder alone.
- **Imports**: the path of the nearest `go.mod` above a folder, and the folder. A package is taken
  by the name it says it has, which may be another than its folder's, or by the one the import
  gives it. `import .` is followed. Where two folders have a `go.mod` of the same name, as examples
  may, each file takes the packages of its own. Without a `go.mod`, only the files of one package
  are followed.
- **A method** may stand in another file than its type. That file has the dependents that name the
  type and call one of the methods it holds.
- **A name before a colon**, as in `Page{Title: t}`, is a field when `Page` is a struct, and a
  value of its own when it is a map or a list.
- **Files for one system**, by `//go:build` or by a name such as `open_linux.go`, are read like the
  rest: where two define the same name, both are given.
- **Tests**: files named `*_test.go`. The count is of functions that `go test` runs: `TestX`,
  `FuzzX` and `ExampleX`.
- **Left out**: files that say `Code generated ... DO NOT EDIT.` at the top, and those in a
  `vendor` or `testdata` folder.
