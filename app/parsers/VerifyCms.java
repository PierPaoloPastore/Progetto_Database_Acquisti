import java.io.IOException;
import org.bouncycastle.cert.X509CertificateHolder;
import org.bouncycastle.cms.CMSException;
import org.bouncycastle.cms.CMSSignedData;
import org.bouncycastle.cms.SignerInformation;
import org.bouncycastle.cms.jcajce.JcaSimpleSignerInfoVerifierBuilder;
import org.bouncycastle.jce.provider.BouncyCastleProvider;

/** Nessun byte su stdout finché tutte le firme non sono verificate. */
public final class VerifyCms {
    public static void main(String[] args) throws Exception {
        try {
            var cms = new CMSSignedData(System.in);
            var signers = cms.getSignerInfos().getSigners();
            if (signers.isEmpty() || cms.getSignedContent() == null) System.exit(2);
            var builder = new JcaSimpleSignerInfoVerifierBuilder()
                    .setProvider(new BouncyCastleProvider());
            for (SignerInformation signer : signers) {
                var matches = cms.getCertificates().getMatches(signer.getSID());
                if (matches.size() != 1) System.exit(2);
                var cert = (X509CertificateHolder) matches.iterator().next();
                if (!signer.verify(builder.build(cert))) System.exit(2);
            }
            cms.getSignedContent().write(System.out);
            if (System.out.checkError()) System.exit(3);
        } catch (CMSException | IOException | IllegalArgumentException e) {
            System.exit(2);
        }
    }
}
