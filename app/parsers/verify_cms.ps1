$ErrorActionPreference = 'Stop'
try {
    $buffer = [IO.MemoryStream]::new()
    [Console]::OpenStandardInput().CopyTo($buffer)
    $cms = [System.Security.Cryptography.Pkcs.SignedCms]::new()
    $cms.Decode($buffer.ToArray())
    if ($cms.SignerInfos.Count -eq 0) { exit 2 }
    foreach ($signer in $cms.SignerInfos) {
        if ($null -eq $signer.Certificate) { exit 2 }
    }
    # Controlla le firme, senza attestare la fiducia nella catena.
    $cms.CheckSignature($true)
    $content = $cms.ContentInfo.Content
    if (!$content.Length) { exit 2 }
    [Console]::OpenStandardOutput().Write($content, 0, $content.Length)
} catch [System.Security.Cryptography.CryptographicException] {
    exit 2
} catch {
    exit 3
}
