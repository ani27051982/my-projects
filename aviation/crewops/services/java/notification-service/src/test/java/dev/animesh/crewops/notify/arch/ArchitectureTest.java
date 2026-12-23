// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.arch;

import static com.tngtech.archunit.lang.syntax.ArchRuleDefinition.noClasses;

import com.tngtech.archunit.core.importer.ImportOption;
import com.tngtech.archunit.junit.AnalyzeClasses;
import com.tngtech.archunit.junit.ArchTest;
import com.tngtech.archunit.lang.ArchRule;

@AnalyzeClasses(packages = "dev.animesh.crewops.notify", importOptions = ImportOption.DoNotIncludeTests.class)
class ArchitectureTest {

    @ArchTest
    static final ArchRule controllersNeverUseRepositories = noClasses()
            .that().resideInAPackage("..api..")
            .should().dependOnClassesThat().resideInAPackage("..store..")
            .because("controllers go through services");

    @ArchTest
    static final ArchRule domainOnlyUsesMappingAnnotations = noClasses()
            .that().resideInAPackage("..domain..")
            .should().dependOnClassesThat().resideInAnyPackage("org.springframework.web..",
                    "org.springframework.kafka..", "..store..", "..service..", "..api..")
            .because("the message document may carry Spring Data mapping annotations, nothing more");

    @ArchTest
    static final ArchRule repositoriesDoNotCallServices = noClasses()
            .that().resideInAPackage("..store..")
            .should().dependOnClassesThat().resideInAnyPackage("..service..", "..api..");
}
