<html><script>function x() { if (a) { b(); } }</script>
<?php if (!function_exists('legacy_report')) {
    function legacy_report($rows) {
        foreach ($rows as $r) { echo "<td>{$r}</td>"; }
        return count_rows($rows);
    }
} ?>
<div>{ unclosed brace in html</div>
<?php
require_once __DIR__ . '/helpers.php';
function count_rows($rows) { return count($rows); }
