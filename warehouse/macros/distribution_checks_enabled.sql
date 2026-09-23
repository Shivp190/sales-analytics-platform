{#
    Whether distribution checks are meaningful for the dataset that was loaded.

    The bands these checks use -- a day's revenue, a month's margin -- describe a
    business at production volume. Below roughly half scale they stop being
    evidence: a 5% dataset carries about two orders a day, so one expensive
    Electronics order makes a day look like a tenfold spike, and one
    heavy-discount month drags margin below any sensible floor. Both happened on
    the first CI-scale run: a day of 18 lines read as an incident, and 2024-11
    read as a margin collapse. Neither was anything.

    Scaling the threshold does not fix it, because variance grows as the sample
    shrinks. So these checks are disabled below the cutoff rather than loosened
    to the point of never firing -- a check that cannot fail is worse than an
    absent one, because it looks like coverage.

    Structural tests are unaffected and run at every scale. What CI loses is the
    distributional layer, which is the layer that needs production volume to
    mean anything.

    dbt's generic-test config parser cannot call a custom macro in `enabled`, so
    YAML tests inline the same comparison. Both read
    distribution_check_min_scale, so the cutoff itself lives in one place.
#}

{% macro distribution_checks_enabled() %}
    {{ return((var('dataset_scale') | float) >= (var('distribution_check_min_scale') | float)) }}
{% endmacro %}
