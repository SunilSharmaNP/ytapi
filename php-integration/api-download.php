<?php
declare(strict_types=1);

require_once __DIR__ . '/api-client.php';

if ($_SERVER['REQUEST_METHOD'] !== 'GET') {
    SSYtDlApiClient::sendJsonError(405, 'METHOD_NOT_ALLOWED', 'Only GET requests are allowed.');
    exit;
}

$jobId = strtolower(trim((string)($_GET['job_id'] ?? '')));
$client = new SSYtDlApiClient();
$client->streamJobFile($jobId);
