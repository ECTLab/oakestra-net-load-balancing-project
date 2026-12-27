% References in the format of the Amirkabir thesis guide, in the order of citation:
%   Safonov, M.; “Paper title”, Venue in italic, Publisher, pp. 251–256, 1982.
%   Van de Vegte, J.; Book Title in italic, 2nd Edition, Prentice Hall, 1990.
%   Company Name; Page Title; Internet address.
% Give Persian entries the field language={persian}.

ENTRY
  { author booktitle edition howpublished journal language note number pages publisher title volume year }
  {}
  { label }

INTEGERS { i n }
STRINGS { s }

FUNCTION {persian}
{ language missing$
    { #0 }
    { language "l" change.case$ "persian" = }
  if$
}

FUNCTION {comma} { persian { "، " } { ", " } if$ }

FUNCTION {semicolon} { persian { "؛ " } { "; " } if$ }

% text field -> text, field
FUNCTION {add}
{ duplicate$ empty$
    { pop$ }
    { comma swap$ * * }
  if$
}

% text field -> text; field
FUNCTION {add.block}
{ duplicate$ empty$
    { pop$ }
    { semicolon swap$ * * }
  if$
}

% field prefix -> prefix field
FUNCTION {tag}
{ swap$ duplicate$ empty$
    { pop$ pop$ "" }
    { * }
  if$
}

FUNCTION {emph}
{ duplicate$ empty$
    { pop$ "" }
    { "{\em " swap$ * "}" * }
  if$
}

FUNCTION {quoted} { persian { "«" title * "»" * } { "“" title * "”" * } if$ }

FUNCTION {authors}
{ author 's :=
  #1 'i :=
  s num.names$ 'n :=
  ""
    { n #1 + i > }
    { i #1 > { semicolon * } 'skip$ if$
      s i persian { "{vv~}{ll}{، ff}" } { "{vv~}{ll}{, jj}{, f.}" } if$ format.name$ *
      i #1 + 'i :=
    }
  while$
}

FUNCTION {begin}
{ newline$
  persian
    'skip$
    { "\begin{LTRbibitems}\resetlatinfont" write$ newline$ }
  if$
  "\bibitem{" cite$ * "}" * write$ newline$
}

FUNCTION {end}
{ add.period$ write$ newline$
  persian
    'skip$
    { "\end{LTRbibitems}" write$ newline$ }
  if$
}

FUNCTION {article}
{ begin
  authors quoted add.block journal emph add
  volume persian { "دوره " } { "Vol. " } if$ tag add
  number persian { "شماره " } { "No. " } if$ tag add
  pages persian { "صفحات " } { "pp. " } if$ tag add
  year add
  end
}

FUNCTION {inproceedings}
{ begin
  authors quoted add.block booktitle emph add publisher add
  pages persian { "صفحات " } { "pp. " } if$ tag add
  year add
  end
}

FUNCTION {incollection} { inproceedings }

FUNCTION {book}
{ begin
  authors title emph add.block
  edition empty$
    { "" }
    { persian { "ویرایش " edition * } { edition " Edition" * } if$ }
  if$ add
  publisher add
  year add
  end
}

FUNCTION {misc}
{ begin
  authors title add.block howpublished add.block note add.block
  end
}

FUNCTION {default.type} { misc }

READ

INTEGERS { count }

FUNCTION {make.label}
{ count #1 + 'count :=
  count int.to.str$ 'label :=
}

FUNCTION {start} { #0 'count := }

EXECUTE {start}

ITERATE {make.label}

FUNCTION {begin.bib}
{ "\begin{thebibliography}{" count int.to.str$ * "}" * write$ newline$ }

EXECUTE {begin.bib}

ITERATE {call.type$}

FUNCTION {end.bib}
{ newline$ "\end{thebibliography}" write$ newline$ }

EXECUTE {end.bib}
