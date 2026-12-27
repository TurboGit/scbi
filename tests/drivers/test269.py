def test(t):
    # check the features with several dashes in their name

    t.sh("""\
cat > scripts.d/feat.yaml <<'END'
plugin: feat
build: |-
  if enabled(one-dash):
      echo one-dash is on
  if enabled(with-two-dashes):
      echo with-two-dashes is on
  echo $(is-enabled with-two-dashes value-on value-off)
END

cat > .scbi <<'END'
[feat]
   enable = one-dash, with-two-dashes
END
""")

    t.runs('./scbi --log:yes feat')
    t.ngrep('is on')
    t.grep('^value-off$')

    # =============== the option, the ini key, the variables

    for cmd in ('./scbi --enable-one-dash --enable-with-two-dashes', './scbi --ini=feat'):
        t.runs(f'{cmd} --log:yes --force feat')
        t.grep('^one-dash is on$')
        t.grep('^with-two-dashes is on$')
        t.grep('^value-on$')

    for var in ('SCBI_with_two_dashes_FEATURE', 'SCBI_feat_with_two_dashes_FEATURE'):
        t.set(var, 'true')
        t.runs('./scbi --log:yes --force feat')
        t.ngrep('^one-dash is on$')
        t.grep('^with-two-dashes is on$')
        t.unset(var)

    #  not the feature of a shorter name

    t.runs('./scbi --log:yes --force --enable-with-two feat')
    t.ngrep('is on')
