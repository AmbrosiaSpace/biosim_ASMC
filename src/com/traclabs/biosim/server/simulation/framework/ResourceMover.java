package com.traclabs.biosim.server.simulation.framework;

import com.traclabs.biosim.server.framework.Malfunction;
import com.traclabs.biosim.server.framework.MalfunctionIntensity;
import com.traclabs.biosim.server.framework.MalfunctionLength;
import com.traclabs.biosim.server.simulation.air.*;
import com.traclabs.biosim.server.simulation.environment.*;
import com.traclabs.biosim.server.simulation.food.*;
import com.traclabs.biosim.server.simulation.power.PowerConsumer;
import com.traclabs.biosim.server.simulation.power.PowerConsumerDefinition;
import com.traclabs.biosim.server.simulation.power.PowerProducer;
import com.traclabs.biosim.server.simulation.power.PowerProducerDefinition;
import com.traclabs.biosim.server.simulation.waste.DryWasteConsumer;
import com.traclabs.biosim.server.simulation.waste.DryWasteConsumerDefinition;
import com.traclabs.biosim.server.simulation.waste.DryWasteProducer;
import com.traclabs.biosim.server.simulation.waste.DryWasteProducerDefinition;
import com.traclabs.biosim.server.simulation.water.*;

/**
 * The basic Resource Mover implementation. Can be configured to take any
 * modules as input, and any modules as output. It takes as much as it can (max
 * taken set by maxFlowRates) from one module and pushes it into another module.
 * Functionally equivalent to an Resource Mover at this point.
 *
 * @author Scott Bell
 */

public class ResourceMover extends SimBioModule implements PowerConsumer, PotableWaterConsumer, GreyWaterConsumer, DirtyWaterConsumer, WaterConsumer, O2Consumer, CO2Consumer, H2Consumer, NitrogenConsumer, AirConsumer, BiomassConsumer, FoodConsumer, DryWasteConsumer, PowerProducer, PotableWaterProducer, GreyWaterProducer, DirtyWaterProducer, O2Producer, CO2Producer, H2Producer, NitrogenProducer, AirProducer, BiomassProducer, FoodProducer, DryWasteProducer {

    // Consumers, Producers
    private final PowerConsumerDefinition myPowerConsumerDefinition;

    private final PotableWaterConsumerDefinition myPotableWaterConsumerDefinition;

    private final GreyWaterConsumerDefinition myGreyWaterConsumerDefinition;

    private final DirtyWaterConsumerDefinition myDirtyWaterConsumerDefinition;

    private final O2ConsumerDefinition myO2ConsumerDefinition;

    private final CO2ConsumerDefinition myCO2ConsumerDefinition;

    private final H2ConsumerDefinition myH2ConsumerDefinition;

    private final NitrogenConsumerDefinition myNitrogenConsumerDefinition;

    private final AirConsumerDefinition myAirConsumerDefinition;

    private final BiomassConsumerDefinition myBiomassConsumerDefinition;

    private final FoodConsumerDefinition myFoodConsumerDefinition;

    private final DryWasteConsumerDefinition myDryWasteConsumerDefinition;

    private final WaterConsumerDefinition myWaterConsumerDefinition;

    private final PowerProducerDefinition myPowerProducerDefinition;

    private final PotableWaterProducerDefinition myPotableWaterProducerDefinition;

    private final GreyWaterProducerDefinition myGreyWaterProducerDefinition;

    private final DirtyWaterProducerDefinition myDirtyWaterProducerDefinition;

    private final O2ProducerDefinition myO2ProducerDefinition;

    private final CO2ProducerDefinition myCO2ProducerDefinition;

    private final H2ProducerDefinition myH2ProducerDefinition;

    private final NitrogenProducerDefinition myNitrogenProducerDefinition;

    private final AirProducerDefinition myAirProducerDefinition;

    private final BiomassProducerDefinition myBiomassProducerDefinition;

    private final FoodProducerDefinition myFoodProducerDefinition;

    private final DryWasteProducerDefinition myDryWasteProducerDefinition;

    private final WaterProducerDefinition myWaterProducerDefinition;

    public ResourceMover(int pID, String pName) {
        super(pID, pName);
        myPowerConsumerDefinition = new PowerConsumerDefinition(this);
        myPotableWaterConsumerDefinition = new PotableWaterConsumerDefinition(
                this);
        myGreyWaterConsumerDefinition = new GreyWaterConsumerDefinition(
                this);
        myDirtyWaterConsumerDefinition = new DirtyWaterConsumerDefinition(
                this);
        myO2ConsumerDefinition = new O2ConsumerDefinition(this);
        myCO2ConsumerDefinition = new CO2ConsumerDefinition(this);
        myH2ConsumerDefinition = new H2ConsumerDefinition(this);
        myNitrogenConsumerDefinition = new NitrogenConsumerDefinition(
                this);
        myAirConsumerDefinition = new AirConsumerDefinition(this);
        myBiomassConsumerDefinition = new BiomassConsumerDefinition(
                this);
        myFoodConsumerDefinition = new FoodConsumerDefinition(this);
        myDryWasteConsumerDefinition = new DryWasteConsumerDefinition(
                this);
        myWaterConsumerDefinition = new WaterConsumerDefinition(this);

        myPowerProducerDefinition = new PowerProducerDefinition(this);
        myPotableWaterProducerDefinition = new PotableWaterProducerDefinition(
                this);
        myGreyWaterProducerDefinition = new GreyWaterProducerDefinition(
                this);
        myDirtyWaterProducerDefinition = new DirtyWaterProducerDefinition(
                this);
        myO2ProducerDefinition = new O2ProducerDefinition(this);
        myCO2ProducerDefinition = new CO2ProducerDefinition(this);
        myH2ProducerDefinition = new H2ProducerDefinition(this);
        myNitrogenProducerDefinition = new NitrogenProducerDefinition(
                this);
        myAirProducerDefinition = new AirProducerDefinition(this);
        myBiomassProducerDefinition = new BiomassProducerDefinition(
                this);
        myFoodProducerDefinition = new FoodProducerDefinition(this);
        myDryWasteProducerDefinition = new DryWasteProducerDefinition(
                this);
        myWaterProducerDefinition = new WaterProducerDefinition(this);
    }

    private static float waterLitersToMoles(float pLiters) {
        return (pLiters * 1000f) / 18.01524f; // 1000g/liter, 18.01524g/mole
    }

    private static float waterMolesToLiters(float pMoles) {
        return (pMoles * 18.01524f) / 1000f; // 1000g/liter, 18.01524g/mole
    }

    public void tick() {
        super.tick();
        getAndPushResources();
    }

    protected void performMalfunctions() {
        for (Malfunction malfunction : myMalfunctions.values()) {
            malfunction.setPerformed(true);
        }
        if (myMalfunctions.size() > 0) {
            myPowerConsumerDefinition.malfunction();
            myPotableWaterConsumerDefinition.malfunction();
            myGreyWaterConsumerDefinition.malfunction();
            myDirtyWaterConsumerDefinition.malfunction();
            myO2ConsumerDefinition.malfunction();
            myCO2ConsumerDefinition.malfunction();
            myH2ConsumerDefinition.malfunction();
            myNitrogenConsumerDefinition.malfunction();
            myAirConsumerDefinition.malfunction();
            myBiomassConsumerDefinition.malfunction();
            myFoodConsumerDefinition.malfunction();
            myDryWasteConsumerDefinition.malfunction();
            myWaterConsumerDefinition.malfunction();

            myPowerProducerDefinition.malfunction();
            myPotableWaterProducerDefinition.malfunction();
            myGreyWaterProducerDefinition.malfunction();
            myDirtyWaterProducerDefinition.malfunction();
            myO2ProducerDefinition.malfunction();
            myCO2ProducerDefinition.malfunction();
            myH2ProducerDefinition.malfunction();
            myNitrogenProducerDefinition.malfunction();
            myAirProducerDefinition.malfunction();
            myBiomassProducerDefinition.malfunction();
            myFoodProducerDefinition.malfunction();
            myDryWasteProducerDefinition.malfunction();
            myWaterProducerDefinition.malfunction();
        }
    }

    /**
     * When true, this module's producers push their DESIRED flow rate instead
     * of only what the matching consumer gathered.
     *
     * <p>A ResourceMover is ordinarily a transport module: for every resource
     * it does {@code producer.push(consumer.gather())}, so it moves a resource
     * from one store to another and can never create one. That is correct for
     * plumbing -- an oxygen injector carrying tank O2 into the cabin -- but it
     * makes a chemical reactor inexpressible, because a reactor's products are
     * not any of its inputs. A producer with no matching consumer silently
     * pushes 0.0 forever.
     *
     * <p>Setting this flag lets a module declare that its inputs are accounted
     * for outside BioSim, so its outputs may be synthesized at the configured
     * rate. It defaults to FALSE, so every existing module -- and every
     * transport Injector in a configuration -- behaves exactly as before.
     *
     * <p>Added for MARSBAR (Ambrosia Space), whose bioreactors take methanol,
     * a resource BioSim has no representation for, and return CO2, food and
     * water that it does. Unlike the two earlier local changes to this fork
     * this is NEW FUNCTIONALITY rather than a missed wiring-up, and it is
     * opt-in for exactly that reason.
     */
    private boolean mySynthesizesOutputs = false;

    public void setSynthesizesOutputs(boolean pSynthesizesOutputs) {
        mySynthesizesOutputs = pSynthesizesOutputs;
    }

    public boolean getSynthesizesOutputs() {
        return mySynthesizesOutputs;
    }

    /**
     * Pushes what was gathered, or the producer's desired rate when this
     * module synthesizes its outputs. {@code pushResourceToStores} already
     * clamps to both the desired and the maximum flow rate, so passing
     * MAX_VALUE yields exactly the configured rate and never more.
     */
    private float pushOrSynthesize(StoreFlowRateControllable pProducer, float pGathered) {
        return pProducer.pushResourceToStores(mySynthesizesOutputs ? Float.MAX_VALUE : pGathered);
    }

    private void getAndPushResources() {
        float powerGathered = myPowerConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myPowerProducerDefinition, powerGathered);

        float potableWaterGathered = myPotableWaterConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myPotableWaterProducerDefinition, potableWaterGathered);

        float greyWaterGathered = myGreyWaterConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myGreyWaterProducerDefinition, greyWaterGathered);

        float dirtyWaterGathered = myDirtyWaterConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myDirtyWaterProducerDefinition, dirtyWaterGathered);

        float biomassGathered = myBiomassConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myBiomassProducerDefinition, biomassGathered);

        float foodGathered = myFoodConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myFoodProducerDefinition, foodGathered);

        float dryWasteGathered = myDryWasteConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myDryWasteProducerDefinition, dryWasteGathered);

        float O2Gathered = myO2ConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myO2ProducerDefinition, O2Gathered);

        float CO2Gathered = myCO2ConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myCO2ProducerDefinition, CO2Gathered);

        float nitrogenGathered = myNitrogenConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myNitrogenProducerDefinition, nitrogenGathered);

        float H2Gathered = myH2ConsumerDefinition
                .getMostResourceFromStores();
        pushOrSynthesize(myH2ProducerDefinition, H2Gathered);

        Air airGathered = myAirConsumerDefinition
                .getMostAirFromEnvironments();
        // TODO currently only pushes to one environment
        if (myAirProducerDefinition.getEnvironments().length > 0)
            myAirProducerDefinition.pushAirToEnvironment(airGathered, 0);
        airGathered = null;
    }

    protected String getMalfunctionName(MalfunctionIntensity pIntensity,
                                        MalfunctionLength pLength) {
        StringBuffer returnBuffer = new StringBuffer();
        if (pIntensity == MalfunctionIntensity.SEVERE_MALF)
            returnBuffer.append("Severe ");
        else if (pIntensity == MalfunctionIntensity.MEDIUM_MALF)
            returnBuffer.append("Medium ");
        else if (pIntensity == MalfunctionIntensity.LOW_MALF)
            returnBuffer.append("Low ");
        if (pLength == MalfunctionLength.TEMPORARY_MALF)
            returnBuffer.append("Temporary Production Reduction");
        else if (pLength == MalfunctionLength.PERMANENT_MALF)
            returnBuffer.append("Permanent Production Reduction");
        return returnBuffer.toString();
    }

    public void reset() {
        super.reset();
        myPowerConsumerDefinition.reset();
        myPotableWaterConsumerDefinition.reset();
        myGreyWaterConsumerDefinition.reset();
        myDirtyWaterConsumerDefinition.reset();
        myO2ConsumerDefinition.reset();
        myCO2ConsumerDefinition.reset();
        myH2ConsumerDefinition.reset();
        myNitrogenConsumerDefinition.reset();
        myAirConsumerDefinition.reset();
        myBiomassConsumerDefinition.reset();
        myFoodConsumerDefinition.reset();
        myDryWasteConsumerDefinition.reset();
        myWaterConsumerDefinition.reset();

        myPowerProducerDefinition.reset();
        myPotableWaterProducerDefinition.reset();
        myGreyWaterProducerDefinition.reset();
        myDirtyWaterProducerDefinition.reset();
        myO2ProducerDefinition.reset();
        myCO2ProducerDefinition.reset();
        myH2ProducerDefinition.reset();
        myNitrogenProducerDefinition.reset();
        myAirProducerDefinition.reset();
        myBiomassProducerDefinition.reset();
        myFoodProducerDefinition.reset();
        myDryWasteProducerDefinition.reset();
        myWaterProducerDefinition.reset();
    }

    public void log() {
    }

    // Consumers
    public PowerConsumerDefinition getPowerConsumerDefinition() {
        return myPowerConsumerDefinition;
    }

    public PotableWaterConsumerDefinition getPotableWaterConsumerDefinition() {
        return myPotableWaterConsumerDefinition;
    }

    public GreyWaterConsumerDefinition getGreyWaterConsumerDefinition() {
        return myGreyWaterConsumerDefinition;
    }

    public DirtyWaterConsumerDefinition getDirtyWaterConsumerDefinition() {
        return myDirtyWaterConsumerDefinition;
    }

    public O2ConsumerDefinition getO2ConsumerDefinition() {
        return myO2ConsumerDefinition;
    }

    public CO2ConsumerDefinition getCO2ConsumerDefinition() {
        return myCO2ConsumerDefinition;
    }

    public NitrogenConsumerDefinition getNitrogenConsumerDefinition() {
        return myNitrogenConsumerDefinition;
    }

    public AirConsumerDefinition getAirConsumerDefinition() {
        return myAirConsumerDefinition;
    }

    public BiomassConsumerDefinition getBiomassConsumerDefinition() {
        return myBiomassConsumerDefinition;
    }

    public FoodConsumerDefinition getFoodConsumerDefinition() {
        return myFoodConsumerDefinition;
    }

    public DryWasteConsumerDefinition getDryWasteConsumerDefinition() {
        return myDryWasteConsumerDefinition;
    }

    public H2ConsumerDefinition getH2ConsumerDefinition() {
        return myH2ConsumerDefinition;
    }

    public WaterConsumerDefinition getWaterConsumerDefinition() {
        return myWaterConsumerDefinition;
    }

    // Producers
    public PowerProducerDefinition getPowerProducerDefinition() {
        return myPowerProducerDefinition;
    }

    public PotableWaterProducerDefinition getPotableWaterProducerDefinition() {
        return myPotableWaterProducerDefinition;
    }

    public GreyWaterProducerDefinition getGreyWaterProducerDefinition() {
        return myGreyWaterProducerDefinition;
    }

    public DirtyWaterProducerDefinition getDirtyWaterProducerDefinition() {
        return myDirtyWaterProducerDefinition;
    }

    public O2ProducerDefinition getO2ProducerDefinition() {
        return myO2ProducerDefinition;
    }

    public CO2ProducerDefinition getCO2ProducerDefinition() {
        return myCO2ProducerDefinition;
    }

    public NitrogenProducerDefinition getNitrogenProducerDefinition() {
        return myNitrogenProducerDefinition;
    }

    public AirProducerDefinition getAirProducerDefinition() {
        return myAirProducerDefinition;
    }

    public BiomassProducerDefinition getBiomassProducerDefinition() {
        return myBiomassProducerDefinition;
    }

    public FoodProducerDefinition getFoodProducerDefinition() {
        return myFoodProducerDefinition;
    }

    public DryWasteProducerDefinition getDryWasteProducerDefinition() {
        return myDryWasteProducerDefinition;
    }

    public H2ProducerDefinition getH2ProducerDefinition() {
        return myH2ProducerDefinition;
    }

    public WaterProducerDefinition getWaterProducerDefinition() {
        return myWaterProducerDefinition;
    }
}