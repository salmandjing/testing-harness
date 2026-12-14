"""The names an SMS test's records go by, for the modules that read them without running a test.
It imports nothing."""

# The stage of the record enabling SMS testing appends: the org objects it created.
SMS_SETUP_STAGE = "SMS setup"
# The stage of the record each SMS test round appends.
SMS_TEST_STAGE = "SMS test"
# The stage of the record SMS cleanup appends per AVA: what it deleted and what it left.
SMS_CLEANUP_STAGE = "SMS cleanup"
