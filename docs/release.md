# Release checklist

## Prepare a source snapshot

1. Review the tracked paths with `git ls-files`. Review the staged diff,
   documentation screenshots, file metadata, examples and test fixtures.
   Use fictional media, machine labels and network examples.
2. Inspect the revision with a secret scanner and review its findings.
   Include commit authors, messages and previous revisions if publishing
   any existing Git history. Revoke exposed credentials before distribution.
3. Build an archive of the reviewed tree from a clean checkout.

```bash
git status --short
git archive --format=tar.gz --prefix=Shrinkarr/ -o ../shrinkarr-source.tar.gz 'HEAD^{tree}'
tar -tzf ../shrinkarr-source.tar.gz
```

The tree archive omits Git metadata and untracked files. It includes every
tracked file unless marked for export exclusion. Review the extracted
archive again. Never distribute an entire development or runtime directory.

## Test the candidate

- Document the application license. Review rights, notices and source
  distribution requirements for the exact packaged dependencies and assets.
- Set the intended software version in `pool.py`. Check the protocol version
  separately. Document migrations, supported platforms and known issues.
- Run the [test suite](guide.md#tests) in an isolated checkout. Build the
  image from the archive. Test first launch with empty data and a read-only
  media mount, then upgrade and roll back using a disposable copy of state.
- On generated media, compare a preview, make a separate copy, interrupt a
  worker and verify recovery. Exercise archive and replace with a second
  backup. Check the original checksum. Test missing storage and full disks.
- Check the [security notes](../SECURITY.md), private reporting channel and
  default access settings. Verify the image contains no local state.
- Publish a prerelease for independent installs before promoting a stable
  tag. Check anonymous access to the intended release, pull by digest on
  a clean host and verify the displayed build. Publish checksums and a
  change log with rollback instructions.
