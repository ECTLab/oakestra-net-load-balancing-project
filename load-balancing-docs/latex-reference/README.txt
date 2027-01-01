HALO LaTeX reference snapshot
Snapshot date: 2027-01-01

This is a byte-for-byte copy of the latest working LaTeX sources at delivery time,
matching thesis revision v22. AUTthesis.pdf is the compiled PDF of these sources. Source-manifest hashes identify this copy.

Main file: AUTthesis.tex (reference style: aut-fa.bst)
Layout: front/ (title, originality pledge, abstract page, contents, symbols), chapters/ (chapter1 to chapter5),
back/ (references, appendix, glossaries, English abstract and title), images/, and figures/
(the four figure PDFs; their editable Visio drawings stay with the thesis).
Algorithm chapter: chapters/chapter3-method.tex, which includes chapter3-1-system-model.tex,
chapter3-2-cluster-manager.tex, chapter3-3-root.tex, chapter3-4-integration.tex and
chapter3-5-example.tex.

The original Persian source text is preserved. The surrounding implementation guides
are English and are the implementation specification for their respective repositories.
The same complete reference snapshot is supplied to both repositories for citation;
this does not assign both implementations to either repository.

Build with Python 3 and XeLaTeX: python build_thesis.py
Install the TeX packages required by commands.tex/AUTthesis.cls, including xepersian.
The source expects B Nazanin, Times New Roman, and IranNastaliq fonts. Font files and
TeX distributions are not bundled. The supplied PDF can be read without those fonts
being installed. The builder uses an isolated _build directory for generated files.

No old PDF revisions, auxiliary build files, backups, or unrelated working documents
are included. sha256_original records original bytes; sha256_lf allows verification of
text files after Git line-ending conversion. Binary files must match original hashes.
